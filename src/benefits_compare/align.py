from __future__ import annotations

import re
from collections import defaultdict

from benefits_compare.contracts import (
    AlignmentStatus,
    BenefitFact,
    BenefitSection,
    DocumentInventory,
    SectionAlignment,
)
from benefits_compare.inventory import BENEFIT_TAXONOMY
from benefits_compare.settings import HarnessSettings

TOKEN_PATTERN = re.compile(r"[a-z0-9&+']+")
STOP_TOKENS = {
    "a",
    "an",
    "and",
    "benefit",
    "benefits",
    "coverage",
    "for",
    "of",
    "plan",
    "plans",
    "program",
    "programs",
    "the",
}
TOKEN_SYNONYMS = {
    "drug": "pharmacy",
    "eap": "assistance",
    "health": "medical",
    "prescription": "pharmacy",
    "rx": "pharmacy",
}
SETTINGS = HarnessSettings()


def align_inventories(old: DocumentInventory, new: DocumentInventory) -> list[SectionAlignment]:
    old_facts = _facts_by_section(old.facts)
    new_facts = _facts_by_section(new.facts)
    for section in old.sections:
        old_facts.setdefault(section.section_id, ())
    for section in new.sections:
        new_facts.setdefault(section.section_id, ())
    old_positions = {section.section_id: index for index, section in enumerate(old.sections)}
    new_positions = {section.section_id: index for index, section in enumerate(new.sections)}

    scored_pairs = [
        _score_pair(
            old_section,
            new_section,
            old_facts,
            new_facts,
            old_positions,
            new_positions,
            len(old.sections),
            len(new.sections),
        )
        for old_section in old.sections
        for new_section in new.sections
    ]
    scored_pairs.sort(
        key=lambda item: (
            -item["score"],
            item["old_section"].section_id,
            item["new_section"].section_id,
        )
    )

    candidates_by_old: dict[str, list[dict[str, object]]] = defaultdict(list)
    candidates_by_new: dict[str, list[dict[str, object]]] = defaultdict(list)
    for pair in scored_pairs:
        if pair["score"] < SETTINGS.alignment_threshold:
            continue
        candidates_by_old[pair["old_section"].section_id].append(pair)
        candidates_by_new[pair["new_section"].section_id].append(pair)
    original_old_margin = {
        section_id: _top_two_margin(candidates)
        for section_id, candidates in candidates_by_old.items()
    }
    original_new_margin = {
        section_id: _top_two_margin(candidates)
        for section_id, candidates in candidates_by_new.items()
    }

    remaining_old = {section.section_id for section in old.sections}
    remaining_new = {section.section_id for section in new.sections}
    alignments: list[SectionAlignment] = []

    for pair in scored_pairs:
        old_section = pair["old_section"]
        new_section = pair["new_section"]
        if pair["score"] < SETTINGS.alignment_threshold:
            continue
        if (
            old_section.section_id not in remaining_old
            or new_section.section_id not in remaining_new
        ):
            continue

        margin = _ambiguity_margin(
            pair,
            remaining_old=remaining_old,
            remaining_new=remaining_new,
            candidates_by_old=candidates_by_old,
            candidates_by_new=candidates_by_new,
            original_old_margin=original_old_margin,
            original_new_margin=original_new_margin,
        )
        status = (
            AlignmentStatus.AMBIGUOUS
            if margin < SETTINGS.ambiguity_margin
            else AlignmentStatus.MATCHED
        )
        alignments.append(
            SectionAlignment(
                alignment_id=_alignment_id(old_section.section_id, new_section.section_id),
                old_section_id=old_section.section_id,
                new_section_id=new_section.section_id,
                score=pair["score"],
                status=status,
                signals=_signals(pair, margin=margin),
                absence_search_terms=(),
            )
        )
        remaining_old.remove(old_section.section_id)
        remaining_new.remove(new_section.section_id)

    for section in old.sections:
        if section.section_id not in remaining_old:
            continue
        alignments.append(
            SectionAlignment(
                alignment_id=_alignment_id(section.section_id, None),
                old_section_id=section.section_id,
                new_section_id=None,
                score=0.0,
                status=AlignmentStatus.OLD_ONLY,
                signals=("status=old_only",),
                absence_search_terms=_absence_search_terms(section, old_facts[section.section_id]),
            )
        )

    for section in new.sections:
        if section.section_id not in remaining_new:
            continue
        alignments.append(
            SectionAlignment(
                alignment_id=_alignment_id(None, section.section_id),
                old_section_id=None,
                new_section_id=section.section_id,
                score=0.0,
                status=AlignmentStatus.NEW_ONLY,
                signals=("status=new_only",),
                absence_search_terms=_absence_search_terms(section, new_facts[section.section_id]),
            )
        )

    return alignments


def _score_pair(
    old_section: BenefitSection,
    new_section: BenefitSection,
    old_facts: dict[str, tuple[BenefitFact, ...]],
    new_facts: dict[str, tuple[BenefitFact, ...]],
    old_positions: dict[str, int],
    new_positions: dict[str, int],
    old_count: int,
    new_count: int,
) -> dict[str, object]:
    heading = _token_similarity(
        _heading_tokens(old_section.heading), _heading_tokens(new_section.heading)
    )
    category = 1.0 if old_section.category == new_section.category else 0.0
    entities = _entity_similarity(
        _entity_tokens(old_section.entity_names),
        _entity_tokens(new_section.entity_names),
    )
    labels = _token_similarity(
        _fact_label_tokens(old_facts[old_section.section_id]),
        _fact_label_tokens(new_facts[new_section.section_id]),
    )
    neighbors = _neighbor_consistency(
        old_index=old_positions[old_section.section_id],
        new_index=new_positions[new_section.section_id],
        old_count=old_count,
        new_count=new_count,
    )
    score = round(
        0.35 * heading + 0.25 * category + 0.20 * entities + 0.15 * labels + 0.05 * neighbors,
        6,
    )

    return {
        "old_section": old_section,
        "new_section": new_section,
        "score": score,
        "heading": heading,
        "category": category,
        "entities": entities,
        "labels": labels,
        "neighbors": neighbors,
    }


def _facts_by_section(facts: tuple[BenefitFact, ...]) -> dict[str, tuple[BenefitFact, ...]]:
    grouped: dict[str, list[BenefitFact]] = defaultdict(list)
    for fact in facts:
        grouped[fact.section_id].append(fact)
    return {section_id: tuple(values) for section_id, values in grouped.items()}


def _ambiguity_margin(
    selected: dict[str, object],
    *,
    remaining_old: set[str],
    remaining_new: set[str],
    candidates_by_old: dict[str, list[dict[str, object]]],
    candidates_by_new: dict[str, list[dict[str, object]]],
    original_old_margin: dict[str, float],
    original_new_margin: dict[str, float],
) -> float:
    selected_score = selected["score"]
    old_section_id = selected["old_section"].section_id
    new_section_id = selected["new_section"].section_id
    alternatives = []

    for candidate in candidates_by_old.get(old_section_id, ()):
        if candidate is selected:
            continue
        candidate_new = candidate["new_section"].section_id
        if candidate_new in remaining_new:
            alternatives.append(candidate["score"])

    for candidate in candidates_by_new.get(new_section_id, ()):
        if candidate is selected:
            continue
        candidate_old = candidate["old_section"].section_id
        if candidate_old in remaining_old:
            alternatives.append(candidate["score"])

    live_margin = 1.0 if not alternatives else round(selected_score - max(alternatives), 6)
    return round(
        min(
            live_margin,
            original_old_margin.get(old_section_id, 1.0),
            original_new_margin.get(new_section_id, 1.0),
        ),
        6,
    )


def _top_two_margin(candidates: list[dict[str, object]]) -> float:
    if len(candidates) < 2:
        return 1.0
    return round(candidates[0]["score"] - candidates[1]["score"], 6)


def _neighbor_consistency(
    *, old_index: int, new_index: int, old_count: int, new_count: int
) -> float:
    old_position = _relative_position(old_index, old_count)
    new_position = _relative_position(new_index, new_count)
    return round(1.0 - abs(old_position - new_position), 6)


def _relative_position(index: int, count: int) -> float:
    if count <= 1:
        return 0.5
    return index / (count - 1)


def _signals(pair: dict[str, object], *, margin: float) -> tuple[str, ...]:
    return (
        f"heading={pair['heading']:.3f}",
        f"category={pair['category']:.3f}",
        f"entities={pair['entities']:.3f}",
        f"labels={pair['labels']:.3f}",
        f"neighbors={pair['neighbors']:.3f}",
        f"margin={margin:.3f}",
    )


def _absence_search_terms(
    section: BenefitSection, facts: tuple[BenefitFact, ...]
) -> tuple[str, ...]:
    terms: list[str] = []
    _append_unique(terms, section.heading)
    for term in _normalized_tokens_in_order(section.heading):
        _append_unique(terms, term)
    for term in BENEFIT_TAXONOMY.get(section.category, (section.category,)):
        _append_unique(terms, term)
    for entity in section.entity_names:
        _append_unique(terms, entity)
    for fact in facts:
        _append_unique(terms, fact.label)
    return tuple(terms)


def _alignment_id(old_section_id: str | None, new_section_id: str | None) -> str:
    left = old_section_id or "none"
    right = new_section_id or "none"
    return f"align:{left}:{right}"


def _heading_tokens(heading: str) -> set[str]:
    return _normalize_tokens(heading)


def _entity_tokens(entities: tuple[str, ...]) -> set[str]:
    tokens: set[str] = set()
    for entity in entities:
        tokens.update(_normalize_tokens(entity))
    return tokens


def _fact_label_tokens(facts: tuple[BenefitFact, ...]) -> set[str]:
    tokens: set[str] = set()
    for fact in facts:
        tokens.update(_normalize_tokens(fact.label))
    return tokens


def _entity_similarity(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return _token_similarity(left, right)


def _token_similarity(left: set[str], right: set[str]) -> float:
    if not left and not right:
        return 1.0
    if not left or not right:
        return 0.0
    intersection = len(left & right)
    union = len(left | right)
    return round(intersection / union, 6)


def _normalize_tokens(value: str) -> set[str]:
    return set(_normalized_tokens_in_order(value))


def _normalized_tokens_in_order(value: str) -> tuple[str, ...]:
    tokens: list[str] = []
    for raw_token in TOKEN_PATTERN.findall(value.lower()):
        if raw_token in STOP_TOKENS:
            continue
        normalized = TOKEN_SYNONYMS.get(raw_token, raw_token)
        if normalized not in tokens:
            tokens.append(normalized)
    return tuple(tokens)


def _append_unique(items: list[str], candidate: str) -> None:
    if candidate and candidate not in items:
        items.append(candidate)
