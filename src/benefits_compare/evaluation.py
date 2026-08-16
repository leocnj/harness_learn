from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import ConfigDict, Field

from benefits_compare.contracts import (
    AlignmentStatus,
    ChangeType,
    FrozenContract,
    Materiality,
    PipelineResult,
    RunStatus,
    VerificationIssue,
)


class GoldAnchor(FrozenContract):
    model_config = ConfigDict(frozen=True, extra="allow")

    anchor_id: str = ""
    category: str = ""
    canonical_category: str | None = None
    materiality: str = ""
    old_value: str | None = None
    new_value: str | None = None
    affected_population: str = ""
    fixture_old_pages: tuple[int, ...] = ()
    fixture_new_pages: tuple[int, ...] = ()
    requires_old_absence_search: bool = False
    absence_search_terms: tuple[str, ...] = ()
    negative_control: bool = False
    review_status: str | None = None


class BenchmarkGold(FrozenContract):
    model_config = ConfigDict(frozen=True, extra="allow")

    benchmark_id: str = ""
    schema_version: int = 0
    review_status: str = ""
    anchors: tuple[GoldAnchor, ...] = ()
    fixture_manifest: str | None = None
    fixture_hashes: dict[str, str] = Field(default_factory=dict)
    sme_caveat: str | None = None


class RecallMetrics(FrozenContract):
    benchmark_id: str
    review_status: str
    valid: bool
    gate_reasons: tuple[str, ...]
    eligible_anchor_ids: tuple[str, ...]
    matched_anchor_ids: tuple[str, ...]
    missed_anchor_ids: tuple[str, ...]
    recall_by_materiality: dict[str, float]
    denominator_by_materiality: dict[str, int]
    numerator_by_materiality: dict[str, int]
    extras: tuple[str, ...]
    rejected_finding_ids: tuple[str, ...]
    negative_control_violations: tuple[str, ...]


_CATEGORY_ALIASES = {
    "coverage": {
        "coverage",
        "medical",
        "medical premium",
        "medical premiums",
        "carrum health",
        "oshi health",
        "pharmacy network",
        "prescription medication",
        "medical deductible footnote",
    },
    "funding": {
        "funding",
        "hsa contributions",
        "healthcare fsa",
        "dependent care fsa",
        "fsa carryover",
        "commuter benefits",
    },
    "administration": {"administration", "administrative"},
    "eligibility": {"eligibility", "enrollment"},
}

_UNSUPPORTED_ISSUE_PREFIXES = (
    "missing_",
    "unsupported_",
    "unresolved_",
    "conflicting_",
    "partial_",
    "incomplete_",
)


def load_benchmark_gold(path: Path) -> BenchmarkGold:
    return BenchmarkGold.model_validate(json.loads(path.read_text(encoding="utf-8")))


def evaluate_recall(
    result: PipelineResult,
    gold: BenchmarkGold,
    *,
    expected_input_hashes: Mapping[str, str],
    require_sme_review: bool = True,
) -> RecallMetrics:
    gate_reasons = _gate_reasons(result, gold, expected_input_hashes, require_sme_review)
    if gate_reasons:
        return _invalid_metrics(gold, gate_reasons)

    assert result.verification is not None
    findings, rejected_finding_ids = _accepted_findings(result)
    evidence_pages = _result_evidence_pages(result)
    used_finding_indexes: set[int] = set()
    negative_indexes: set[int] = set()
    matched: list[str] = []
    negative_violations: list[str] = []
    numerator: dict[str, int] = {}
    denominator: dict[str, int] = {}

    for anchor in gold.anchors:
        if anchor.negative_control:
            for index, finding in enumerate(findings):
                if _finding_matches(finding, anchor, evidence_pages, result):
                    negative_indexes.add(index)
                    negative_violations.append(_finding_id(finding, index))
            continue

        denominator[anchor.materiality] = denominator.get(anchor.materiality, 0) + 1
        for index, finding in enumerate(findings):
            if index in used_finding_indexes:
                continue
            if not _finding_matches(finding, anchor, evidence_pages, result):
                continue
            used_finding_indexes.add(index)
            matched.append(anchor.anchor_id)
            numerator[anchor.materiality] = numerator.get(anchor.materiality, 0) + 1
            break

    missed = tuple(
        anchor.anchor_id
        for anchor in gold.anchors
        if not anchor.negative_control and anchor.anchor_id not in matched
    )
    extras = tuple(
        _finding_id(finding, index)
        for index, finding in enumerate(findings)
        if index not in used_finding_indexes and index not in negative_indexes
    )
    recall = {
        materiality: numerator.get(materiality, 0) / total
        for materiality, total in denominator.items()
    }
    return RecallMetrics(
        benchmark_id=gold.benchmark_id,
        review_status=gold.review_status,
        valid=True,
        gate_reasons=(),
        eligible_anchor_ids=tuple(
            anchor.anchor_id for anchor in gold.anchors if not anchor.negative_control
        ),
        matched_anchor_ids=tuple(matched),
        missed_anchor_ids=missed,
        recall_by_materiality=recall,
        denominator_by_materiality=denominator,
        numerator_by_materiality=numerator,
        extras=extras,
        rejected_finding_ids=rejected_finding_ids,
        negative_control_violations=tuple(negative_violations),
    )


def _gate_reasons(
    result: PipelineResult,
    gold: BenchmarkGold,
    expected_input_hashes: Mapping[str, str],
    require_sme_review: bool,
) -> tuple[str, ...]:
    reasons: set[str] = set()
    if result.run_status is not RunStatus.COMPLETE:
        reasons.add("run_status_incomplete")
    if result.verification is None:
        reasons.add("verification_missing")
    elif not result.verification.complete:
        reasons.add("verification_incomplete")

    actual_hashes = result.metadata.get("input_hashes")
    if not isinstance(actual_hashes, Mapping) or dict(actual_hashes) != dict(expected_input_hashes):
        reasons.add("input_hash_mismatch")
    required_hash_keys = {"old", "new"}
    if set(gold.fixture_hashes) != required_hash_keys:
        reasons.add("fixture_manifest_hash_missing")
    elif dict(gold.fixture_hashes) != dict(expected_input_hashes):
        reasons.add("fixture_manifest_hash_mismatch")

    if gold.schema_version != 2:
        reasons.add("gold_schema_version_invalid")
    if not gold.benchmark_id:
        reasons.add("benchmark_id_missing")
    reasons.update(_gold_shape_reasons(gold))
    if require_sme_review and gold.review_status != "sme_reviewed":
        reasons.add("gold_not_sme_reviewed")
    return tuple(sorted(reasons))


def _gold_shape_reasons(gold: BenchmarkGold) -> set[str]:
    reasons: set[str] = set()
    ids = [anchor.anchor_id for anchor in gold.anchors]
    if any(not anchor_id for anchor_id in ids):
        reasons.add("anchor_id_missing")
    if len(ids) != len(set(ids)):
        reasons.add("duplicate_anchor_id")
    valid_materialities = {member.value for member in Materiality}
    for anchor in gold.anchors:
        if anchor.materiality not in valid_materialities:
            reasons.add("anchor_materiality_invalid")
        if not anchor.category or not anchor.affected_population:
            reasons.add("anchor_required_field_missing")
        if anchor.old_value is not None and not anchor.fixture_old_pages:
            reasons.add("anchor_old_page_missing")
        if anchor.new_value is not None and not anchor.fixture_new_pages:
            reasons.add("anchor_new_page_missing")
        if _required_pages(anchor, "old") and not _pages_valid(anchor.fixture_old_pages):
            reasons.add("anchor_old_page_invalid")
        if _required_pages(anchor, "new") and not _pages_valid(anchor.fixture_new_pages):
            reasons.add("anchor_new_page_invalid")
        if not _required_pages(anchor, "old") and not _pages_valid(anchor.fixture_old_pages):
            reasons.add("anchor_old_page_invalid")
        if not _required_pages(anchor, "new") and not _pages_valid(anchor.fixture_new_pages):
            reasons.add("anchor_new_page_invalid")
    return reasons


def _required_pages(anchor: GoldAnchor, side: str) -> bool:
    value = anchor.old_value if side == "old" else anchor.new_value
    pages = anchor.fixture_old_pages if side == "old" else anchor.fixture_new_pages
    if value is not None:
        return True
    # An absent side is legal only for an explicit addition/removal.
    return bool(pages)


def _pages_valid(pages: tuple[int, ...]) -> bool:
    return all(isinstance(page, int) and 1 <= page <= 3 for page in pages)


def _invalid_metrics(gold: BenchmarkGold, reasons: tuple[str, ...]) -> RecallMetrics:
    return RecallMetrics(
        benchmark_id=gold.benchmark_id,
        review_status=gold.review_status,
        valid=False,
        gate_reasons=reasons,
        eligible_anchor_ids=(),
        matched_anchor_ids=(),
        missed_anchor_ids=(),
        recall_by_materiality={},
        denominator_by_materiality={},
        numerator_by_materiality={},
        extras=(),
        rejected_finding_ids=(),
        negative_control_violations=(),
    )


def _accepted_findings(result: PipelineResult) -> tuple[tuple[Any, ...], tuple[str, ...]]:
    verification = result.verification
    assert verification is not None
    rejected = {
        issue.finding_id
        for issue in verification.issues
        if issue.finding_id is not None and _issue_is_unsupported(issue)
    }
    evidence_ids = {
        evidence.evidence_id
        for inventory in (result.old_inventory, result.new_inventory)
        if inventory is not None
        for evidence in inventory.evidence
    }
    accepted: list[Any] = []
    for finding in verification.findings:
        finding_id = _finding_id(finding, len(accepted))
        all_evidence_ids = set(finding.old_evidence_ids + finding.new_evidence_ids)
        if finding_id in rejected or not all_evidence_ids.issubset(evidence_ids):
            rejected.add(finding_id)
            continue
        accepted.append(finding)
    return tuple(accepted), tuple(sorted(rejected))


def _issue_is_unsupported(issue: VerificationIssue) -> bool:
    if issue.finding_id is None or issue.code == "packet_warning":
        return False
    return (
        issue.severity in {Materiality.HIGH, Materiality.CRITICAL}
        or issue.code.startswith(_UNSUPPORTED_ISSUE_PREFIXES)
        or issue.code in {"ambiguous_candidate_coverage", "missing_absence_search"}
    )


def _result_evidence_pages(result: PipelineResult) -> dict[str, dict[str, tuple[int, ...]]]:
    pages: dict[str, dict[str, tuple[int, ...]]] = {}
    for finding in result.verification.findings if result.verification else ():
        finding_pages = pages.setdefault(finding.finding_id, {})
        for side, inventory in (("old", result.old_inventory), ("new", result.new_inventory)):
            evidence_by_id = (
                {item.evidence_id: item.pdf_page for item in inventory.evidence}
                if inventory is not None
                else {}
            )
            finding_pages[side] = tuple(
                evidence_by_id[evidence_id]
                for evidence_id in getattr(finding, f"{side}_evidence_ids")
                if evidence_id in evidence_by_id
            )
    return pages


def _finding_matches(
    finding: Any,
    anchor: GoldAnchor,
    evidence_pages: Mapping[str, Mapping[str, tuple[int, ...]]],
    result: PipelineResult,
) -> bool:
    expected_category = anchor.canonical_category or anchor.category
    if _canonical_category(finding.benefit_category) != _canonical_category(expected_category):
        return False
    if _signature(finding.old_value) != _signature(anchor.old_value):
        return False
    if _signature(finding.new_value) != _signature(anchor.new_value):
        return False
    if not _population_signature(anchor.affected_population).issubset(
        _population_signature(finding.affected_population)
    ):
        return False
    finding_pages = evidence_pages.get(finding.finding_id, {})
    if anchor.fixture_old_pages and not set(anchor.fixture_old_pages).intersection(
        finding_pages.get("old", ())
    ):
        return False
    if anchor.fixture_new_pages and not set(anchor.fixture_new_pages).intersection(
        finding_pages.get("new", ())
    ):
        return False
    return not anchor.requires_old_absence_search or _absence_provenance(result, finding, anchor)


def _absence_provenance(result: PipelineResult, finding: Any, anchor: GoldAnchor) -> bool:
    matches = tuple(
        candidate
        for candidate in result.candidates
        if _candidate_claim_matches(finding, candidate)
        and "absence search" in {_normalized(source) for source in candidate.detector_sources}
        and _absence_alignment_matches(result, finding, candidate, anchor)
    )
    return len(matches) == 1


def _candidate_claim_matches(finding: Any, candidate: Any) -> bool:
    if _canonical_category(finding.benefit_category) != _canonical_category(
        candidate.benefit_category
    ):
        return False
    if _text(finding.change_type) != _text(candidate.change_type):
        return False
    if _signature(finding.old_value) != _signature(candidate.old_value):
        return False
    if _signature(finding.new_value) != _signature(candidate.new_value):
        return False
    if not _population_signature(finding.affected_population).issubset(
        _population_signature(candidate.affected_population)
    ):
        return False
    for side in ("old", "new"):
        finding_ids = set(getattr(finding, f"{side}_evidence_ids"))
        candidate_ids = set(getattr(candidate, f"{side}_evidence_ids"))
        if bool(finding_ids) != bool(candidate_ids):
            return False
        if finding_ids and not finding_ids.intersection(candidate_ids):
            return False
    return True


def _absence_alignment_matches(
    result: PipelineResult,
    finding: Any,
    candidate: Any,
    anchor: GoldAnchor,
) -> bool:
    candidate_evidence = set(candidate.old_evidence_ids + candidate.new_evidence_ids)
    expected_terms = {_normalized(term) for term in anchor.absence_search_terms if _normalized(term)}
    for alignment in result.alignments:
        change_type = _text(finding.change_type)
        status = _text(alignment.status)
        if change_type == ChangeType.ADDED.value:
            if status == AlignmentStatus.NEW_ONLY.value:
                alignment_evidence = _section_evidence_ids(
                    result.new_inventory, alignment.new_section_id
                )
            elif status == AlignmentStatus.MATCHED.value:
                alignment_evidence = _section_evidence_ids(
                    result.old_inventory, alignment.old_section_id
                ) | _section_evidence_ids(result.new_inventory, alignment.new_section_id)
                if "fact diff" not in {_normalized(source) for source in candidate.detector_sources}:
                    continue
            else:
                continue
        elif change_type == ChangeType.REMOVED.value:
            if status != AlignmentStatus.OLD_ONLY.value:
                continue
            alignment_evidence = _section_evidence_ids(result.old_inventory, alignment.old_section_id)
        else:
            continue
        if not candidate_evidence.intersection(alignment_evidence):
            continue
        alignment_terms = _normalized(" ".join(alignment.absence_search_terms))
        if expected_terms and not all(term in alignment_terms for term in expected_terms):
            continue
        return True
    return False


def _section_evidence_ids(inventory: Any, section_id: str | None) -> set[str]:
    if inventory is None or section_id is None:
        return set()
    section = next(
        (item for item in inventory.sections if item.section_id == section_id),
        None,
    )
    if section is None:
        return set()
    evidence_ids = set(section.evidence_ids)
    facts = {fact.fact_id: fact for fact in inventory.facts}
    for fact_id in section.fact_ids:
        fact = facts.get(fact_id)
        if fact is not None:
            evidence_ids.update(fact.evidence_ids)
    return evidence_ids


def _canonical_category(value: Any) -> str:
    normalized = _normalized(value)
    for canonical, aliases in _CATEGORY_ALIASES.items():
        if normalized in {_normalized(alias) for alias in aliases}:
            return canonical
    return normalized


def _population_signature(value: Any) -> set[str]:
    normalized = _normalized(value)
    aliases = {
        "team member only": "employee_only",
        "employee only": "employee_only",
        "employees only": "employee_only",
        "full time": "full_time",
        "part time": "part_time",
        "coverage tier": "coverage_tier",
        "salary band": "salary_band",
        "employment class": "employment_class",
    }
    for source, target in aliases.items():
        normalized = normalized.replace(source, target)
    return {token for token in normalized.split() if token}


def _finding_id(finding: Any, index: int) -> str:
    value = getattr(finding, "finding_id", None)
    return str(value or f"finding-{index}")


def _text(value: Any) -> str:
    return "" if value is None else str(getattr(value, "value", value))


def _normalized(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _text(value).lower()).strip()


def _signature(value: Any) -> str:
    return re.sub(r"\s+", " ", _normalized(value))
