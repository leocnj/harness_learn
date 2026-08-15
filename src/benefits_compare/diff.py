from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from collections.abc import Iterable, Sequence

from benefits_compare.contracts import (
    AlignmentStatus,
    BenefitFact,
    BenefitSection,
    CandidateFinding,
    ChangeType,
    DocumentInventory,
    EvidenceRef,
    SectionAlignment,
)

_SPACE_PATTERN = re.compile(r"\s+")
_PUNCTUATION_PATTERN = re.compile(r"[^a-z0-9]+")
_FOOTNOTE_MARKER_PATTERN = re.compile(r"\s*(?:\[\d+\]|\(\d+\)|\b\d+[).])\s*", re.IGNORECASE)
_EXCEPTION_PATTERN = re.compile(r"\bexcept\s+[^,;.]+", re.IGNORECASE)
_MODALITY_PATTERN = re.compile(
    r"\b(?:may|must|shall|can|cannot|not|no|only|after)\b", re.IGNORECASE
)
_NEGATION_PATTERN = re.compile(r"\b(?:not|no|without|never|cannot)\b", re.IGNORECASE)
_CURRENCY_PATTERN = re.compile(r"\$\s*[\d,]+(?:\.\d+)?")
_ENTITY_LABEL_PATTERN = re.compile(
    r"\b(?:administrator|carrier|vendor|network|plan|formulary)\b", re.IGNORECASE
)

_NUMERIC_TYPES = {
    "age",
    "count",
    "currency",
    "currency_range",
    "date",
    "percentage",
}


def detect_changes(
    old: DocumentInventory,
    new: DocumentInventory,
    alignments: Sequence[SectionAlignment],
) -> list[CandidateFinding]:
    """Emit deterministic change candidates for aligned document inventories.

    Alignment is authoritative for section pairing, but fact absence is checked against
    the complete opposite inventory so a moved fact is not reported as a removal/addition.
    The function deliberately reports candidates only; materiality is assigned separately.
    """

    old_sections = {section.section_id: section for section in old.sections}
    new_sections = {section.section_id: section for section in new.sections}
    old_facts = _facts_by_section(old)
    new_facts = _facts_by_section(new)
    all_old_facts = tuple(old.facts)
    all_new_facts = tuple(new.facts)
    old_evidence = {item.evidence_id: item for item in old.evidence}
    new_evidence = {item.evidence_id: item for item in new.evidence}
    coverage_complete = old.document.complete and new.document.complete

    candidates: list[CandidateFinding] = []
    for alignment in sorted(alignments, key=lambda item: item.alignment_id):
        old_section = old_sections.get(alignment.old_section_id or "")
        new_section = new_sections.get(alignment.new_section_id or "")

        if alignment.status in {AlignmentStatus.MATCHED, AlignmentStatus.AMBIGUOUS}:
            if old_section is None or new_section is None:
                continue
            candidates.extend(
                _diff_aligned_sections(
                    old_section,
                    new_section,
                    old_facts.get(old_section.section_id, ()),
                    new_facts.get(new_section.section_id, ()),
                    all_old_facts,
                    all_new_facts,
                    old_evidence,
                    new_evidence,
                    coverage_complete,
                )
            )
            candidates.extend(
                _diff_section_entities(
                    old_section,
                    new_section,
                    old_facts.get(old_section.section_id, ()),
                    new_facts.get(new_section.section_id, ()),
                    old_evidence,
                    new_evidence,
                    coverage_complete,
                )
            )
        elif alignment.status is AlignmentStatus.NEW_ONLY and new_section is not None:
            if not coverage_complete:
                continue
            candidate = _section_addition(
                new_section,
                new_facts.get(new_section.section_id, ()),
                alignment,
                new_evidence,
                coverage_complete,
            )
            if candidate is not None:
                candidates.append(candidate)
        elif alignment.status is AlignmentStatus.OLD_ONLY and old_section is not None:
            if not coverage_complete:
                continue
            candidate = _section_removal(
                old_section,
                old_facts.get(old_section.section_id, ()),
                alignment,
                old_evidence,
                coverage_complete,
            )
            if candidate is not None:
                candidates.append(candidate)

    return _deduplicate_and_sort(candidates)


def _diff_aligned_sections(
    old_section: BenefitSection,
    new_section: BenefitSection,
    old_facts: tuple[BenefitFact, ...],
    new_facts: tuple[BenefitFact, ...],
    all_old_facts: tuple[BenefitFact, ...],
    all_new_facts: tuple[BenefitFact, ...],
    old_evidence: dict[str, EvidenceRef],
    new_evidence: dict[str, EvidenceRef],
    coverage_complete: bool,
) -> list[CandidateFinding]:
    pairs, unmatched_old, unmatched_new = _match_facts(
        old_facts,
        new_facts,
        old_evidence,
        new_evidence,
    )
    candidates: list[CandidateFinding] = []

    for old_fact, new_fact in pairs:
        candidate = _fact_change(
            old_section,
            new_section,
            old_fact,
            new_fact,
            old_evidence,
            new_evidence,
            coverage_complete,
        )
        if candidate is not None:
            candidates.append(candidate)

    for fact in unmatched_old:
        if not coverage_complete or not _fact_is_absent(fact, all_new_facts):
            continue
        if not _fact_evidence_ids_valid(fact, old_evidence):
            continue
        candidates.append(
            _fact_addition_or_removal(
                old_section,
                new_section,
                old_fact=fact,
                new_fact=None,
                old_evidence=old_evidence,
                new_evidence=new_evidence,
            )
        )

    for fact in unmatched_new:
        if not coverage_complete or not _fact_is_absent(fact, all_old_facts):
            continue
        if not _fact_evidence_ids_valid(fact, new_evidence):
            continue
        candidates.append(
            _fact_addition_or_removal(
                old_section,
                new_section,
                old_fact=None,
                new_fact=fact,
                old_evidence=old_evidence,
                new_evidence=new_evidence,
            )
        )

    return candidates


def _match_facts(
    old_facts: tuple[BenefitFact, ...],
    new_facts: tuple[BenefitFact, ...],
    old_evidence: dict[str, EvidenceRef],
    new_evidence: dict[str, EvidenceRef],
) -> tuple[list[tuple[BenefitFact, BenefitFact]], list[BenefitFact], list[BenefitFact]]:
    possible: list[tuple[int, str, str, BenefitFact, BenefitFact]] = []
    for old_fact in old_facts:
        for new_fact in new_facts:
            score = _fact_match_score(old_fact, new_fact, old_evidence, new_evidence)
            if score <= 0:
                continue
            possible.append((score, old_fact.fact_id, new_fact.fact_id, old_fact, new_fact))

    possible.sort(key=lambda item: (-item[0], item[1], item[2]))
    used_old: set[str] = set()
    used_new: set[str] = set()
    pairs: list[tuple[BenefitFact, BenefitFact]] = []
    for _, _, _, old_fact, new_fact in possible:
        if old_fact.fact_id in used_old or new_fact.fact_id in used_new:
            continue
        used_old.add(old_fact.fact_id)
        used_new.add(new_fact.fact_id)
        pairs.append((old_fact, new_fact))

    pairs.sort(key=lambda item: (item[0].fact_id, item[1].fact_id))
    unmatched_old = sorted(
        (fact for fact in old_facts if fact.fact_id not in used_old),
        key=lambda fact: fact.fact_id,
    )
    unmatched_new = sorted(
        (fact for fact in new_facts if fact.fact_id not in used_new),
        key=lambda fact: fact.fact_id,
    )
    return pairs, unmatched_old, unmatched_new


def _fact_match_score(
    old_fact: BenefitFact,
    new_fact: BenefitFact,
    old_evidence: dict[str, EvidenceRef],
    new_evidence: dict[str, EvidenceRef],
) -> int:
    if _normalize_label(old_fact.label) != _normalize_label(new_fact.label):
        return 0

    score = 100
    if _normalize_context(old_fact.context) == _normalize_context(new_fact.context):
        score += 50
    if old_fact.value_type == new_fact.value_type:
        score += 20
    elif old_fact.value_type in _NUMERIC_TYPES and new_fact.value_type in _NUMERIC_TYPES:
        score += 10
    old_location = _evidence_location_signature(old_fact, old_evidence)
    new_location = _evidence_location_signature(new_fact, new_evidence)
    if old_location == new_location or _evidence_location_anchor(
        old_fact, old_evidence
    ) == _evidence_location_anchor(new_fact, new_evidence):
        score += 10
    return score


def _fact_change(
    old_section: BenefitSection,
    new_section: BenefitSection,
    old_fact: BenefitFact,
    new_fact: BenefitFact,
    old_evidence: dict[str, EvidenceRef],
    new_evidence: dict[str, EvidenceRef],
    coverage_complete: bool,
) -> CandidateFinding | None:
    if not _fact_evidence_ids_valid(old_fact, old_evidence) or not _fact_evidence_ids_valid(
        new_fact, new_evidence
    ):
        return None
    context_changed = _normalize_context(old_fact.context) != _normalize_context(new_fact.context)
    if _facts_semantically_equal(old_fact, new_fact):
        return None

    old_value = _display_value(old_fact)
    new_value = _display_value(new_fact)
    tags = _change_tags(old_section, new_section, old_fact, new_fact, old_value, new_value)
    if context_changed and _fact_values_and_qualifiers_equal(old_fact, new_fact):
        change_type = ChangeType.TEXT_CHANGED
        tags = tuple(sorted(set(tags) | {"context_changed"}))
    else:
        change_type = _change_type(old_fact, new_fact, old_value, new_value)
    sources = {"fact-diff"}
    if context_changed:
        sources.add("context-diff")
    if not coverage_complete:
        sources.add("coverage-incomplete")
    if change_type is ChangeType.QUALIFIER_CHANGED:
        sources.add("qualifier-diff")
    if change_type is ChangeType.ENTITY_CHANGED:
        sources.add("entity-diff")
    if old_fact.evidence_ids and new_fact.evidence_ids:
        sources.add("evidence-location")
    return _candidate(
        category=new_section.category or old_section.category,
        tags=tags,
        change_type=change_type,
        old_value=old_value,
        new_value=new_value,
        old_evidence_ids=old_fact.evidence_ids,
        new_evidence_ids=new_fact.evidence_ids,
        affected_population=_affected_population(old_fact, new_fact),
        detector_sources=tuple(sorted(sources)),
    )


def _fact_addition_or_removal(
    old_section: BenefitSection,
    new_section: BenefitSection,
    *,
    old_fact: BenefitFact | None,
    new_fact: BenefitFact | None,
    old_evidence: dict[str, EvidenceRef],
    new_evidence: dict[str, EvidenceRef],
) -> CandidateFinding:
    fact = old_fact or new_fact
    assert fact is not None
    old_value = _display_value(old_fact) if old_fact is not None else None
    new_value = _display_value(new_fact) if new_fact is not None else None
    tags = _change_tags(
        old_section,
        new_section,
        old_fact,
        new_fact,
        old_value,
        new_value,
    )
    if old_fact is not None:
        tags = tuple(sorted(set(tags) | {"coverage_removed"}))
    return _candidate(
        category=new_section.category or old_section.category,
        tags=tags,
        change_type=ChangeType.REMOVED if old_fact is not None else ChangeType.ADDED,
        old_value=old_value,
        new_value=new_value,
        old_evidence_ids=old_fact.evidence_ids if old_fact is not None else (),
        new_evidence_ids=new_fact.evidence_ids if new_fact is not None else (),
        affected_population=_affected_population(old_fact, new_fact),
        detector_sources=("absence-search", "fact-diff", "positive-evidence"),
    )


def _section_addition(
    section: BenefitSection,
    facts: tuple[BenefitFact, ...],
    alignment: SectionAlignment,
    evidence: dict[str, EvidenceRef],
    coverage_complete: bool,
) -> CandidateFinding | None:
    if not coverage_complete:
        return None
    evidence_ids = _section_evidence_ids(section, facts, evidence)
    if not evidence_ids or not alignment.absence_search_terms:
        return None
    fact = _representative_fact(facts)
    value = _display_value(fact) if fact is not None else _section_entity_value(section)
    context = fact.context if fact is not None else section.heading
    tags = _section_tags(section, facts, added=True)
    return _candidate(
        category=section.category,
        tags=tags,
        change_type=ChangeType.ADDED,
        old_value=None,
        new_value=value,
        old_evidence_ids=(),
        new_evidence_ids=evidence_ids,
        affected_population=context,
        detector_sources=("absence-search", "positive-evidence", "section-alignment"),
    )


def _section_removal(
    section: BenefitSection,
    facts: tuple[BenefitFact, ...],
    alignment: SectionAlignment,
    evidence: dict[str, EvidenceRef],
    coverage_complete: bool,
) -> CandidateFinding | None:
    if not coverage_complete:
        return None
    evidence_ids = _section_evidence_ids(section, facts, evidence)
    if not evidence_ids or not alignment.absence_search_terms:
        return None
    fact = _representative_fact(facts)
    value = _display_value(fact) if fact is not None else _section_entity_value(section)
    context = fact.context if fact is not None else section.heading
    tags = _section_tags(section, facts, added=False)
    return _candidate(
        category=section.category,
        tags=tags,
        change_type=ChangeType.REMOVED,
        old_value=value,
        new_value=None,
        old_evidence_ids=evidence_ids,
        new_evidence_ids=(),
        affected_population=context,
        detector_sources=("absence-search", "positive-evidence", "section-alignment"),
    )


def _diff_section_entities(
    old_section: BenefitSection,
    new_section: BenefitSection,
    old_facts: tuple[BenefitFact, ...],
    new_facts: tuple[BenefitFact, ...],
    old_evidence: dict[str, EvidenceRef],
    new_evidence: dict[str, EvidenceRef],
    coverage_complete: bool,
) -> list[CandidateFinding]:
    old_entities = {_normalize_entity(value): value for value in old_section.entity_names}
    new_entities = {_normalize_entity(value): value for value in new_section.entity_names}
    if old_entities.keys() == new_entities.keys():
        return []

    changed_pairs = {
        (
            _normalize_entity(_display_value(old_fact) or ""),
            _normalize_entity(_display_value(new_fact) or ""),
        )
        for old_fact, new_fact in _match_facts(old_facts, new_facts, old_evidence, new_evidence)[0]
        if not _facts_semantically_equal(old_fact, new_fact)
    }
    removed = sorted(set(old_entities) - set(new_entities))
    added = sorted(set(new_entities) - set(old_entities))
    if any((old_name, new_name) in changed_pairs for old_name in removed for new_name in added):
        return []

    old_value = ", ".join(old_entities[name] for name in removed) or None
    new_value = ", ".join(new_entities[name] for name in added) or None
    old_ids = _section_evidence_ids(old_section, old_facts, old_evidence)
    new_ids = _section_evidence_ids(new_section, new_facts, new_evidence)
    if not old_ids or not new_ids:
        return []
    tags = set(_section_tags(new_section, new_facts, added=False))
    tags.update(
        {"network" if "network" in _normalize_label(new_section.heading) else "vendor_rename"}
    )
    return [
        _candidate(
            category=new_section.category or old_section.category,
            tags=tuple(sorted(tags)),
            change_type=ChangeType.ENTITY_CHANGED,
            old_value=old_value,
            new_value=new_value,
            old_evidence_ids=old_ids,
            new_evidence_ids=new_ids,
            affected_population=_section_context(old_section, new_section, old_facts, new_facts),
            detector_sources=(
                "coverage-incomplete" if not coverage_complete else "entity-diff",
                "section-diff",
            ),
        )
    ]


def _candidate(
    *,
    category: str,
    tags: Iterable[str],
    change_type: ChangeType,
    old_value: str | None,
    new_value: str | None,
    old_evidence_ids: Iterable[str],
    new_evidence_ids: Iterable[str],
    affected_population: str,
    detector_sources: Iterable[str],
) -> CandidateFinding:
    context = affected_population.strip() or "unspecified"
    old_ids = _unique_tuple(old_evidence_ids)
    new_ids = _unique_tuple(new_evidence_ids)
    return CandidateFinding(
        finding_id=_finding_id(category, context, old_value, new_value),
        benefit_category=category,
        secondary_tags=tuple(sorted(set(tags))),
        change_type=change_type,
        old_value=old_value,
        new_value=new_value,
        old_evidence_ids=old_ids,
        new_evidence_ids=new_ids,
        affected_population=context,
        detector_sources=tuple(sorted(set(detector_sources))),
    )


def _facts_by_section(inventory: DocumentInventory) -> dict[str, tuple[BenefitFact, ...]]:
    by_id = {fact.fact_id: fact for fact in inventory.facts}
    grouped: dict[str, list[BenefitFact]] = defaultdict(list)
    for section in inventory.sections:
        selected = [by_id[fact_id] for fact_id in section.fact_ids if fact_id in by_id]
        if not selected:
            selected = [fact for fact in inventory.facts if fact.section_id == section.section_id]
        grouped[section.section_id].extend(selected)
    for fact in inventory.facts:
        if fact.section_id not in grouped:
            grouped[fact.section_id].append(fact)
    return {
        section_id: tuple(sorted(facts, key=lambda fact: fact.fact_id))
        for section_id, facts in grouped.items()
    }


def _facts_semantically_equal(old_fact: BenefitFact, new_fact: BenefitFact) -> bool:
    return (
        _semantic_value(old_fact) == _semantic_value(new_fact)
        and _normalized_qualifiers(old_fact) == _normalized_qualifiers(new_fact)
        and old_fact.value_type == new_fact.value_type
        and _normalize_context(old_fact.context) == _normalize_context(new_fact.context)
    )


def _fact_values_and_qualifiers_equal(old_fact: BenefitFact, new_fact: BenefitFact) -> bool:
    return (
        _semantic_value(old_fact) == _semantic_value(new_fact)
        and _normalized_qualifiers(old_fact) == _normalized_qualifiers(new_fact)
        and old_fact.value_type == new_fact.value_type
    )


def _semantic_value(fact: BenefitFact) -> str | None:
    normalized = fact.normalized_value
    if normalized is not None:
        return _normalize_semantic_text(normalized)
    if fact.raw_value is None:
        return None
    return _normalize_semantic_text(fact.raw_value)


def _normalized_qualifiers(fact: BenefitFact) -> tuple[str, ...]:
    values = {
        _normalize_semantic_text(value)
        for value in fact.qualifiers
        if not _is_footnote_marker_only(value)
    }
    return tuple(sorted(values))


def _change_type(
    old_fact: BenefitFact,
    new_fact: BenefitFact,
    old_value: str | None,
    new_value: str | None,
) -> ChangeType:
    if _is_entity_fact(old_fact, new_fact):
        return ChangeType.ENTITY_CHANGED
    if _is_qualifier_change(old_fact, new_fact):
        return ChangeType.QUALIFIER_CHANGED
    if old_fact.value_type in _NUMERIC_TYPES or new_fact.value_type in _NUMERIC_TYPES:
        return ChangeType.NUMERIC_CHANGED
    if old_value != new_value:
        return ChangeType.TEXT_CHANGED
    return ChangeType.QUALIFIER_CHANGED


def _is_qualifier_change(old_fact: BenefitFact, new_fact: BenefitFact) -> bool:
    if _normalized_qualifiers(old_fact) != _normalized_qualifiers(new_fact):
        return True
    old_value = _semantic_value(old_fact) or ""
    new_value = _semantic_value(new_fact) or ""
    return _qualifier_base(old_value) == _qualifier_base(new_value) and _qualifier_signature(
        old_value
    ) != _qualifier_signature(new_value)


def _is_entity_fact(old_fact: BenefitFact, new_fact: BenefitFact) -> bool:
    if old_fact.value_type == "vendor" or new_fact.value_type == "vendor":
        return True
    return bool(
        _ENTITY_LABEL_PATTERN.search(old_fact.label) or _ENTITY_LABEL_PATTERN.search(new_fact.label)
    )


def _change_tags(
    old_section: BenefitSection,
    new_section: BenefitSection,
    old_fact: BenefitFact | None,
    new_fact: BenefitFact | None,
    old_value: str | None,
    new_value: str | None,
) -> tuple[str, ...]:
    fact = new_fact or old_fact
    assert fact is not None
    text = " ".join(
        value
        for value in (
            old_section.heading,
            new_section.heading,
            fact.label,
            fact.context,
            old_value or "",
            new_value or "",
        )
        if value
    ).lower()
    tags: set[str] = set()
    if any(term in text for term in ("premium", "payroll deduction")):
        tags.add("premium")
    if "deductible" in text:
        tags.add("deductible")
    if "coinsurance" in text:
        tags.add("coinsurance")
    if any(term in text for term in ("out-of-pocket maximum", "out of pocket maximum", "oop max")):
        tags.add("oop_max")
    if "network" in f"{old_section.heading} {new_section.heading} {fact.label}".lower():
        tags.add("network")
    if (
        any(
            term in f"{old_section.heading} {new_section.heading} {fact.label}".lower()
            for term in ("administrator", "carrier", "vendor", "formulary")
        )
        or fact.value_type == "vendor"
    ):
        tags.add("vendor_rename")
    if any(
        term in text
        for term in ("contribution limit", "contribution maximum", "hsa limit", "fsa limit")
    ):
        tags.add("contribution_limit")
    if "incentive" in text:
        tags.add("incentive")
    if any(term in text for term in ("procedure", "prior authorization", "preauthorization")):
        tags.add("procedure")
    if "rollover" in text or "carryover" in text:
        tags.add("rollover")
    if any(term in text for term in ("contact", "phone", "email")):
        tags.add("contact")
    if "http://" in text or "https://" in text or "www." in text or "url" in text:
        tags.add("url")
    if old_fact is not None and new_fact is None:
        if _is_plan_section(old_section):
            tags.add("plan_removed")
        if _is_eligibility_section(old_section):
            tags.add("eligibility_loss")
    if _is_not_covered(new_value) or (
        old_fact is not None and new_fact is None and old_section.category == "coverage"
    ):
        tags.add("coverage_removed")
    if (
        old_fact is not None
        and new_fact is not None
        and _is_funding_reduction(old_value, new_value, old_section, new_section)
    ):
        tags.add("funding_reduction")
    if _is_eligibility_loss(old_value, new_value, old_section, new_section):
        tags.add("eligibility_loss")
    if (
        old_fact is not None
        and new_fact is not None
        and _normalize_context(old_fact.context) != _normalize_context(new_fact.context)
    ):
        tags.add("context_changed")
        if _context_dimension(old_fact.context, "population") != _context_dimension(
            new_fact.context, "population"
        ):
            tags.add("population_changed")
        if _context_dimension(old_fact.context, "plan") != _context_dimension(
            new_fact.context, "plan"
        ):
            tags.add("plan_changed")
    return tuple(sorted(tags))


def _section_tags(
    section: BenefitSection, facts: tuple[BenefitFact, ...], *, added: bool
) -> tuple[str, ...]:
    tags: set[str] = set()
    text = " ".join(
        (section.heading, section.category, *section.entity_names, *(fact.label for fact in facts))
    ).lower()
    if _is_plan_section(section):
        tags.add("plan_removed" if not added else "plan_added")
    if _is_eligibility_section(section):
        tags.add("eligibility_loss" if not added else "eligibility_added")
    if not added and section.category == "coverage":
        tags.add("coverage_removed")
    if "network" in text:
        tags.add("network")
    if any(term in text for term in ("vendor", "administrator", "carrier")) or section.entity_names:
        tags.add("vendor_rename")
    if added and section.category == "coverage":
        tags.add("coverage_added")
    return tuple(sorted(tags))


def _section_evidence_ids(
    section: BenefitSection,
    facts: tuple[BenefitFact, ...],
    evidence: dict[str, EvidenceRef],
) -> tuple[str, ...]:
    ids = list(section.evidence_ids)
    for fact in facts:
        ids.extend(fact.evidence_ids)
    if not ids or any(evidence_id not in evidence for evidence_id in ids):
        return ()
    return _unique_tuple(ids)


def _fact_evidence_ids_valid(fact: BenefitFact, evidence: dict[str, EvidenceRef]) -> bool:
    return bool(fact.evidence_ids) and all(
        evidence_id in evidence for evidence_id in fact.evidence_ids
    )


def _fact_is_absent(fact: BenefitFact, opposite_facts: tuple[BenefitFact, ...]) -> bool:
    return not any(
        _normalize_label(fact.label) == _normalize_label(other.label)
        and _normalize_context(fact.context) == _normalize_context(other.context)
        for other in opposite_facts
    )


def _representative_fact(facts: tuple[BenefitFact, ...]) -> BenefitFact | None:
    return min(facts, key=lambda fact: fact.fact_id) if facts else None


def _section_entity_value(section: BenefitSection) -> str:
    return ", ".join(section.entity_names) or section.heading


def _affected_population(old_fact: BenefitFact | None, new_fact: BenefitFact | None) -> str:
    if old_fact is None:
        return (
            new_fact.context if new_fact is not None else "unspecified"
        ).strip() or "unspecified"
    if new_fact is None:
        return old_fact.context.strip() or "unspecified"
    if _normalize_context(old_fact.context) == _normalize_context(new_fact.context):
        return new_fact.context.strip() or old_fact.context.strip() or "unspecified"
    return f"old: {old_fact.context}; new: {new_fact.context}"


def _section_context(
    old_section: BenefitSection,
    new_section: BenefitSection,
    old_facts: tuple[BenefitFact, ...],
    new_facts: tuple[BenefitFact, ...],
) -> str:
    old_fact = _representative_fact(old_facts)
    new_fact = _representative_fact(new_facts)
    if old_fact is not None or new_fact is not None:
        return _affected_population(old_fact, new_fact)
    return new_section.heading or old_section.heading


def _display_value(fact: BenefitFact | None) -> str | None:
    if fact is None:
        return None
    if fact.raw_value is not None and fact.raw_value.strip():
        return fact.raw_value.strip()
    return fact.normalized_value


def _is_not_covered(value: str | None) -> bool:
    return value is not None and "not covered" in value.lower()


def _is_funding_reduction(
    old_value: str | None,
    new_value: str | None,
    old_section: BenefitSection,
    new_section: BenefitSection,
) -> bool:
    if old_section.category != "funding" and new_section.category != "funding":
        return False
    old_amounts = _amounts(old_value)
    new_amounts = _amounts(new_value)
    return bool(old_amounts and new_amounts and sum(new_amounts) < sum(old_amounts))


def _is_eligibility_loss(
    old_value: str | None,
    new_value: str | None,
    old_section: BenefitSection,
    new_section: BenefitSection,
) -> bool:
    text = " ".join(
        (old_section.heading, new_section.heading, old_value or "", new_value or "")
    ).lower()
    if (
        old_section.category != "eligibility"
        and new_section.category != "eligibility"
        and "eligible" not in text
    ):
        return False
    old_positive = any(
        term in (old_value or "").lower() for term in ("eligible", "included", "yes", "covered")
    )
    new_negative = any(
        term in (new_value or "").lower()
        for term in ("not eligible", "excluded", "no", "not covered")
    )
    return old_positive and new_negative


def _is_plan_section(section: BenefitSection) -> bool:
    return "plan" in section.heading.lower() or section.category == "plan"


def _is_eligibility_section(section: BenefitSection) -> bool:
    return section.category == "eligibility" or "eligib" in section.heading.lower()


def _evidence_location_signature(
    fact: BenefitFact,
    evidence: dict[str, EvidenceRef],
) -> tuple[tuple[str, ...], ...]:
    signatures: list[tuple[str, ...]] = []
    for evidence_id in fact.evidence_ids:
        item = evidence.get(evidence_id)
        if item is None:
            continue
        prefix = (
            "evidence",
            item.source_filename,
            item.source_sha256,
            str(item.pdf_page),
            item.printed_page or "",
            "section",
            *item.section_path,
        )
        if item.table_context is not None:
            signatures.append(
                (
                    *prefix,
                    "table",
                    item.table_context.table_id,
                    str(item.table_context.row_index),
                    str(item.table_context.column_index),
                    *(value.lower() for value in item.table_context.row_labels),
                    *(value.lower() for value in item.table_context.column_labels),
                )
            )
        else:
            signatures.append((*prefix, "text"))
    return tuple(sorted(signatures))


def _evidence_location_anchor(
    fact: BenefitFact,
    evidence: dict[str, EvidenceRef],
) -> tuple[tuple[str, ...], ...]:
    anchors: list[tuple[str, ...]] = []
    for evidence_id in fact.evidence_ids:
        item = evidence.get(evidence_id)
        if item is None:
            continue
        if item.table_context is not None:
            anchors.append(
                (
                    "table",
                    *(value.lower() for value in item.table_context.row_labels),
                    *(value.lower() for value in item.table_context.column_labels),
                    str(item.table_context.row_index),
                    str(item.table_context.column_index),
                )
            )
        else:
            anchors.append(("text", *(value.lower() for value in item.section_path)))
    return tuple(sorted(anchors))


def _change_type_is_numeric(value_type: str) -> bool:
    return value_type in _NUMERIC_TYPES


def _qualifier_base(value: str) -> str:
    value = _EXCEPTION_PATTERN.sub("", value)
    value = _MODALITY_PATTERN.sub("", value)
    return _PUNCTUATION_PATTERN.sub(" ", value).strip()


def _qualifier_signature(value: str) -> tuple[str, ...]:
    tokens: list[str] = []
    if _NEGATION_PATTERN.search(value):
        tokens.append("negation")
    if _EXCEPTION_PATTERN.search(value):
        tokens.append("exception")
    if re.search(r"\bmay\b", value, re.IGNORECASE):
        tokens.append("may")
    if re.search(r"\bmust\b|\bshall\b", value, re.IGNORECASE):
        tokens.append("must")
    if re.search(r"\bonly\b", value, re.IGNORECASE):
        tokens.append("only")
    if re.search(r"after\s+deductible", value, re.IGNORECASE):
        tokens.append("after_deductible")
    return tuple(tokens)


def _normalize_label(value: str) -> str:
    return _PUNCTUATION_PATTERN.sub(" ", value.lower()).strip()


def _normalize_context(value: str) -> str:
    parts = tuple(
        _SPACE_PATTERN.sub(" ", part.lower()).strip() for part in value.split("|") if part.strip()
    )
    if len(parts) > 1 and all("=" in part for part in parts):
        return " | ".join(sorted(parts))
    return _SPACE_PATTERN.sub(" ", value.lower()).strip()


def _context_dimension(context: str, dimension: str) -> str | None:
    prefix = f"{dimension}="
    for part in context.split("|"):
        cleaned = part.strip()
        if cleaned.lower().startswith(prefix):
            return _normalize_context(cleaned[len(prefix) :])
    return None


def _normalize_entity(value: str) -> str:
    return _normalize_label(value)


def _normalize_semantic_text(value: str) -> str:
    return _SPACE_PATTERN.sub(" ", _FOOTNOTE_MARKER_PATTERN.sub(" ", value.lower())).strip()


def _is_footnote_marker_only(value: str) -> bool:
    return bool(re.fullmatch(r"\s*(?:footnote\s*:)?\s*\d+\s*", value, re.IGNORECASE))


def _amounts(value: str | None) -> list[float]:
    if value is None:
        return []
    return [
        float(match.replace("$", "").replace(",", "").strip())
        for match in _CURRENCY_PATTERN.findall(value)
    ]


def _unique_tuple(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(value for value in values if value))


def _section_key(section: BenefitSection) -> str:
    return section.section_id


def _finding_id(
    category: str,
    context: str,
    old_value: str | None,
    new_value: str | None,
) -> str:
    payload = "\x1f".join((category, context, old_value or "", new_value or ""))
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return f"finding:{digest[:16]}"


def _deduplicate_and_sort(candidates: list[CandidateFinding]) -> list[CandidateFinding]:
    by_id: dict[str, CandidateFinding] = {}
    for candidate in candidates:
        existing = by_id.get(candidate.finding_id)
        if existing is None:
            by_id[candidate.finding_id] = candidate
            continue
        by_id[candidate.finding_id] = existing.model_copy(
            update={
                "old_evidence_ids": _unique_tuple(
                    (*existing.old_evidence_ids, *candidate.old_evidence_ids)
                ),
                "new_evidence_ids": _unique_tuple(
                    (*existing.new_evidence_ids, *candidate.new_evidence_ids)
                ),
                "detector_sources": _unique_tuple(
                    (*existing.detector_sources, *candidate.detector_sources)
                ),
            }
        )
    return sorted(by_id.values(), key=lambda candidate: candidate.finding_id)
