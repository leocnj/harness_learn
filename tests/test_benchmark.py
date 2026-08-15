from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from benefits_compare.contracts import (
    AlignmentStatus,
    AssessedFinding,
    AssessmentBatch,
    BenefitSection,
    ChangeType,
    ComparisonRequest,
    CoverageLedger,
    DataClassification,
    DocumentArtifact,
    DocumentInventory,
    EvidenceRef,
    EvidenceStatus,
    ExtractionStatus,
    Materiality,
    PacketResult,
    PageArtifact,
    PipelineResult,
    ReviewStatus,
    RunStatus,
    SectionAlignment,
    VerificationIssue,
    VerificationResult,
)
from benefits_compare.ingest import extract_pdf, sha256_file

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLD_PATH = REPO_ROOT / "benchmarks" / "old-national-2025-2026" / "gold.json"
OLD_PDF = REPO_ROOT / "data" / "old-national-2025-new-hire-benefits-guide.pdf"
NEW_PDF = REPO_ROOT / "data" / "old-national-2026-new-hire-benefits-guide.pdf"


@dataclass(frozen=True)
class BenchmarkMetrics:
    recall: dict[str, float]
    unsupported_reported: dict[str, int]
    matched_anchor_ids: tuple[str, ...]
    extras: tuple[str, ...]
    negative_control_violations: tuple[str, ...] = ()
    gate_failed: bool = False
    gate_reason: str | None = None
    rejected_issue_ids: tuple[str, ...] = ()
    rejected_issue_messages: tuple[str, ...] = ()

    @property
    def review_burden(self) -> int:
        return len(self.extras)


def _value(item: Any, key: str, default: Any = None) -> Any:
    if isinstance(item, Mapping):
        return item.get(key, default)
    return getattr(item, key, default)


def _text(value: Any) -> str:
    return "" if value is None else str(getattr(value, "value", value))


def _normalized(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _text(value).lower()).strip()


def _signature(value: Any) -> str:
    normalized = _normalized(value)
    return re.sub(r"\s+", " ", normalized)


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


def _finding_matches(
    finding: Any,
    anchor: Mapping[str, Any],
    evidence_pages: Mapping[str, Mapping[str, tuple[int, ...]]] | None = None,
    absence_provenance: Mapping[str, bool] | None = None,
) -> bool:
    if _canonical_category(_value(finding, "benefit_category")) != _canonical_category(
        anchor.get("canonical_category", anchor["category"])
    ):
        return False
    if _signature(_value(finding, "old_value")) != _signature(anchor.get("old_value")):
        return False
    if _signature(_value(finding, "new_value")) != _signature(anchor.get("new_value")):
        return False

    expected_population = _population_signature(anchor["affected_population"])
    actual_population = _population_signature(_value(finding, "affected_population"))
    if not expected_population.issubset(actual_population):
        return False

    page_context = evidence_pages or {}
    finding_pages = {
        side: page_context.get(_text(_value(finding, "finding_id")), {}).get(side, ())
        for side in ("old", "new")
    }
    old_pages = set(anchor.get("old_pages", ()))
    new_pages = set(anchor.get("new_pages", ()))
    if old_pages and not old_pages.intersection(finding_pages["old"]):
        return False
    if new_pages and not new_pages.intersection(finding_pages["new"]):
        return False
    if not anchor.get("requires_old_absence_search"):
        return True
    return bool(
        absence_provenance and absence_provenance.get(_text(_value(finding, "finding_id")), False)
    )


def _findings(result: Any) -> tuple[Any, ...]:
    verification = getattr(result, "verification", None)
    if verification is not None:
        return tuple(verification.findings)
    if isinstance(result, Mapping):
        if isinstance(result.get("verification"), Mapping):
            return tuple(result["verification"].get("findings", ()))
        for key in ("findings", "verified_findings"):
            if key in result:
                return tuple(result[key])
        return ()
    for key in ("findings", "verified_findings"):
        value = getattr(result, key, None)
        if value is not None:
            return tuple(value)
    return tuple(result) if isinstance(result, Iterable) else ()


def _result_evidence_pages(result: Any) -> dict[str, dict[str, tuple[int, ...]]]:
    old_inventory = _value(result, "old_inventory")
    new_inventory = _value(result, "new_inventory")
    pages: dict[str, dict[str, tuple[int, ...]]] = {}
    # Page lookup is performed from finding evidence IDs, not from model fields.
    for finding in _findings(result):
        pages_for_finding = pages.setdefault(_text(_value(finding, "finding_id")), {})
        for side, inventory in (("old", old_inventory), ("new", new_inventory)):
            evidence_by_id = {
                _text(_value(item, "evidence_id")): int(_value(item, "pdf_page"))
                for item in _value(inventory, "evidence", ())
            }
            pages_for_finding[side] = tuple(
                evidence_by_id[evidence_id]
                for evidence_id in _value(finding, f"{side}_evidence_ids", ())
                if evidence_id in evidence_by_id
            )
    return pages


def _candidate_claim_matches(finding: Any, candidate: Any) -> bool:
    if _canonical_category(_value(finding, "benefit_category")) != _canonical_category(
        _value(candidate, "benefit_category")
    ):
        return False
    if _text(_value(finding, "change_type")) != _text(_value(candidate, "change_type")):
        return False
    if _signature(_value(finding, "old_value")) != _signature(_value(candidate, "old_value")):
        return False
    if _signature(_value(finding, "new_value")) != _signature(_value(candidate, "new_value")):
        return False
    finding_population = _population_signature(_value(finding, "affected_population"))
    candidate_population = _population_signature(_value(candidate, "affected_population"))
    if not finding_population.issubset(candidate_population):
        return False
    for side in ("old", "new"):
        finding_ids = set(_value(finding, f"{side}_evidence_ids", ()))
        candidate_ids = set(_value(candidate, f"{side}_evidence_ids", ()))
        if bool(finding_ids) != bool(candidate_ids):
            return False
        if finding_ids and not finding_ids.intersection(candidate_ids):
            return False
    return True


def _section_evidence_ids(inventory: Any, section_id: str | None) -> set[str]:
    if section_id is None:
        return set()
    section = next(
        (
            item
            for item in _value(inventory, "sections", ())
            if _value(item, "section_id") == section_id
        ),
        None,
    )
    if section is None:
        return set()
    evidence_ids = set(_value(section, "evidence_ids", ()))
    facts_by_id = {_text(_value(fact, "fact_id")): fact for fact in _value(inventory, "facts", ())}
    evidence_ids.update(
        evidence_id
        for fact_id in _value(section, "fact_ids", ())
        for evidence_id in _value(facts_by_id.get(fact_id), "evidence_ids", ())
    )
    return evidence_ids


def _absence_alignment_matches(
    result: PipelineResult,
    finding: Any,
    candidate: Any,
    anchor: Mapping[str, Any],
) -> bool:
    candidate_evidence = set(
        _value(candidate, "old_evidence_ids", ()) + _value(candidate, "new_evidence_ids", ())
    )
    expected_terms = {
        _normalized(term) for term in anchor.get("absence_search_terms", ()) if _normalized(term)
    }
    for alignment in result.alignments:
        change_type = _text(_value(finding, "change_type"))
        status = _text(_value(alignment, "status"))
        if change_type == ChangeType.ADDED.value:
            if status == AlignmentStatus.NEW_ONLY.value:
                alignment_evidence = _section_evidence_ids(
                    result.new_inventory, _value(alignment, "new_section_id")
                )
            elif status == AlignmentStatus.MATCHED.value:
                alignment_evidence = _section_evidence_ids(
                    result.old_inventory, _value(alignment, "old_section_id")
                ) | _section_evidence_ids(result.new_inventory, _value(alignment, "new_section_id"))
                if "fact diff" not in {
                    _normalized(source) for source in _value(candidate, "detector_sources", ())
                }:
                    continue
            else:
                continue
        elif change_type == ChangeType.REMOVED.value:
            if status != AlignmentStatus.OLD_ONLY.value:
                continue
            alignment_evidence = _section_evidence_ids(
                result.old_inventory, _value(alignment, "old_section_id")
            )
        else:
            continue
        if not candidate_evidence.intersection(alignment_evidence):
            continue
        alignment_terms = _normalized(" ".join(_value(alignment, "absence_search_terms", ())))
        if status == AlignmentStatus.NEW_ONLY.value and (
            not expected_terms
            or not alignment_terms
            or not all(term in alignment_terms for term in expected_terms)
        ):
            continue
        if (
            status == AlignmentStatus.MATCHED.value
            and expected_terms
            and not all(term in alignment_terms for term in expected_terms)
        ):
            continue
        return True
    return False


def _absence_provenance(
    result: Any,
    finding: Any,
    anchor: Mapping[str, Any],
) -> bool:
    if not isinstance(result, PipelineResult):
        return False
    matching_candidates = tuple(
        candidate
        for candidate in result.candidates
        if _candidate_claim_matches(finding, candidate)
        and "absence search"
        in {_normalized(source) for source in _value(candidate, "detector_sources", ())}
        and _absence_alignment_matches(result, finding, candidate, anchor)
    )
    return len(matching_candidates) == 1


_UNSUPPORTED_ISSUE_PREFIXES = (
    "missing_",
    "unsupported_",
    "unresolved_",
    "conflicting_",
    "partial_",
    "incomplete_",
)


def _issue_is_unsupported(issue: VerificationIssue) -> bool:
    if issue.finding_id is None or issue.code == "packet_warning":
        return False
    return (
        issue.severity in {Materiality.HIGH, Materiality.CRITICAL}
        or issue.code.startswith(_UNSUPPORTED_ISSUE_PREFIXES)
        or issue.code in {"ambiguous_candidate_coverage", "missing_absence_search"}
    )


def _rejected_materialities(result: Any) -> dict[str, Materiality]:
    rejected: dict[str, Materiality] = {}
    for issue in _rejected_issues(result):
        if issue.finding_id is not None:
            rejected.setdefault(issue.finding_id, issue.severity)
    return rejected


def _rejected_issues(result: Any) -> tuple[VerificationIssue, ...]:
    verification = (
        result if isinstance(result, VerificationResult) else getattr(result, "verification", None)
    )
    if not isinstance(verification, VerificationResult):
        return ()
    return tuple(issue for issue in verification.issues if _issue_is_unsupported(issue))


def _scoring_gate_reason(sample_result: Any) -> str | None:
    if isinstance(sample_result, PipelineResult):
        if sample_result.run_status is not RunStatus.COMPLETE:
            return f"run_status is {sample_result.run_status.value}"
        if sample_result.verification is None:
            return "verification is missing"
        if not sample_result.verification.complete:
            return "verification is incomplete"
        return None
    if isinstance(sample_result, VerificationResult):
        return None if sample_result.complete else "verification is incomplete"
    return (
        "unsupported scoring input; PipelineResult or VerificationResult "
        f"required, got {type(sample_result).__name__}"
    )


def score_against_gold(sample_result: Any, gold: Mapping[str, Any]) -> BenchmarkMetrics:
    """Score findings deterministically against one-to-one provisional anchors."""

    gate_reason = _scoring_gate_reason(sample_result)
    if gate_reason is not None:
        rejected_issues = _rejected_issues(sample_result)
        rejected = _rejected_materialities(sample_result)
        return BenchmarkMetrics(
            recall={},
            unsupported_reported={
                materiality: sum(
                    1 for severity in rejected.values() if severity.value == materiality
                )
                for materiality in ("critical", "high", "medium", "low")
            },
            matched_anchor_ids=(),
            extras=(),
            gate_failed=True,
            gate_reason=gate_reason,
            rejected_issue_ids=tuple(
                issue.finding_id for issue in rejected_issues if issue.finding_id is not None
            ),
            rejected_issue_messages=tuple(issue.message for issue in rejected_issues),
        )

    anchors = tuple(gold["anchors"])
    findings = _findings(sample_result)
    evidence_pages = _result_evidence_pages(sample_result)
    used_findings: set[int] = set()
    negative_indices: set[int] = set()
    matched: list[str] = []
    negative_control_violations: list[str] = []
    matched_by_materiality: dict[str, int] = {}
    totals_by_materiality: dict[str, int] = {}

    for anchor in anchors:
        if anchor.get("negative_control"):
            for index, finding in enumerate(findings):
                if _finding_matches(finding, anchor, evidence_pages):
                    negative_indices.add(index)
                    negative_control_violations.append(
                        _text(_value(finding, "finding_id", f"finding-{index}"))
                    )
            continue
        materiality = str(anchor["materiality"])
        totals_by_materiality[materiality] = totals_by_materiality.get(materiality, 0) + 1
        for index, finding in enumerate(findings):
            if index in used_findings or not _finding_matches(
                finding,
                anchor,
                evidence_pages,
                {
                    _text(_value(finding, "finding_id")): _absence_provenance(
                        sample_result, finding, anchor
                    )
                },
            ):
                continue
            used_findings.add(index)
            matched.append(str(anchor["anchor_id"]))
            matched_by_materiality[materiality] = matched_by_materiality.get(materiality, 0) + 1
            break

    recall = {
        materiality: matched_by_materiality.get(materiality, 0) / total
        for materiality, total in totals_by_materiality.items()
    }
    unsupported: dict[str, int] = {
        materiality.value: sum(
            1
            for rejected in _rejected_materialities(sample_result).values()
            if rejected.value == materiality.value
        )
        for materiality in Materiality
    }
    for index in negative_indices:
        materiality = _text(_value(findings[index], "materiality", "unknown"))
        unsupported[materiality] = unsupported.get(materiality, 0) + 1

    extras = tuple(
        str(_value(finding, "finding_id", f"finding-{index}"))
        for index, finding in enumerate(findings)
        if index not in used_findings and index not in negative_indices
    )
    return BenchmarkMetrics(
        recall=recall,
        unsupported_reported={
            materiality: unsupported.get(materiality, 0)
            for materiality in ("critical", "high", "medium", "low")
        },
        matched_anchor_ids=tuple(matched),
        extras=extras,
        negative_control_violations=tuple(negative_control_violations),
    )


@pytest.fixture
def gold() -> dict[str, Any]:
    return json.loads(GOLD_PATH.read_text(encoding="utf-8"))


@pytest.fixture
def sample_result() -> PipelineResult:
    return _sample_pipeline_result(
        tuple(
            finding
            for finding in _FIXED_SAMPLE_FINDINGS
            if not finding.finding_id.endswith("footnote-number")
        )
    )


def test_gold_recall_gates(sample_result: Any, gold: Mapping[str, Any]) -> None:
    metrics = score_against_gold(sample_result, gold)

    assert metrics.recall["critical"] == 1.0
    assert metrics.recall["high"] == 1.0
    assert metrics.recall["medium"] >= 0.95
    assert metrics.unsupported_reported["critical"] == 0
    assert metrics.unsupported_reported["high"] == 0


def test_extras_are_review_burden_not_false_recall(gold: Mapping[str, Any]) -> None:
    extra = _contract_finding(
        "extra-review-item",
        "administration",
        ChangeType.ADDED,
        None,
        "unseeded change",
        "team member only",
        None,
        None,
        Materiality.LOW,
    )
    expected = (*sample_result_without_negative_control(), extra)

    metrics = score_against_gold(_sample_pipeline_result(expected), gold)

    assert metrics.recall["high"] == 1.0
    assert metrics.review_burden == 1
    assert metrics.extras == ("extra-review-item",)


def test_score_requires_value_population_and_page_overlap(
    gold: Mapping[str, Any],
) -> None:
    wrong = next(
        finding
        for finding in _FIXED_SAMPLE_FINDINGS
        if finding.finding_id == "sample-healthcare-fsa-limit"
    ).model_copy(
        update={
            "new_value": "$3,500",
            "affected_population": "spouse",
            "new_evidence_ids": ("new-wrong",),
        }
    )

    metrics = score_against_gold(_sample_pipeline_result((wrong,)), gold)

    assert metrics.recall["medium"] == 0.0
    assert metrics.extras == ("sample-healthcare-fsa-limit",)


def test_gold_is_provisional_until_sme_review(gold: Mapping[str, Any]) -> None:
    assert gold["review_status"] == "provisional_machine_assisted"
    assert "insurance SME" in gold["sme_caveat"]
    assert {item["review_status"] for item in gold["anchors"]} == {"provisional_machine_assisted"}


def _sample_paths_or_skip() -> tuple[Path, Path]:
    missing = [
        str(path.relative_to(REPO_ROOT)) for path in (OLD_PDF, NEW_PDF) if not path.is_file()
    ]
    if missing:
        pytest.skip(f"offline sample PDFs absent: {', '.join(missing)}")
    return OLD_PDF, NEW_PDF


def test_offline_samples_have_expected_coverage_and_tables() -> None:
    old_path, new_path = _sample_paths_or_skip()
    old_hash = sha256_file(old_path)
    new_hash = sha256_file(new_path)
    assert re.fullmatch(r"[0-9a-f]{64}", old_hash)
    assert re.fullmatch(r"[0-9a-f]{64}", new_hash)

    old_document = extract_pdf(old_path)
    new_document = extract_pdf(new_path)

    assert old_document.page_count == 38
    assert new_document.page_count == 40
    assert old_document.source_sha256 == old_hash
    assert new_document.source_sha256 == new_hash
    assert all(
        page.extraction_status not in {ExtractionStatus.IMAGE_ONLY, ExtractionStatus.EMPTY}
        for document in (old_document, new_document)
        for page in document.pages
    )
    assert old_document.pages[7].tables
    assert new_document.pages[8].tables
    assert old_document.pages[17].tables
    assert new_document.pages[19].tables


@pytest.mark.live_gemini
def test_live_sample_comparison_is_opt_in(gold: Mapping[str, Any], tmp_path: Path) -> None:
    """Run the end-to-end acceptance gate only when explicitly selected."""

    old_path, new_path = _sample_paths_or_skip()
    from benefits_compare.contracts import ComparisonRequest, DataClassification
    from benefits_compare.gemini_cli import GeminiCliRunner
    from benefits_compare.pipeline import run_comparison
    from benefits_compare.settings import HarnessSettings

    request = ComparisonRequest(
        old=str(old_path),
        new=str(new_path),
        output=str(tmp_path / "live-output"),
        classification=DataClassification.APPROVED_INTERNAL,
        model="gemini-3.5-flash",
    )
    result = run_comparison(request, GeminiCliRunner(HarnessSettings.from_env()))

    metrics = _score_live_result(result, gold)
    assert metrics.recall["critical"] == 1.0
    assert metrics.recall["high"] == 1.0
    assert metrics.recall["medium"] >= 0.95
    assert metrics.unsupported_reported["critical"] == 0
    assert metrics.unsupported_reported["high"] == 0


def _contract_finding(
    finding_id: str,
    category: str,
    change_type: ChangeType,
    old_value: str | None,
    new_value: str | None,
    population: str,
    old_evidence_id: str | None,
    new_evidence_id: str | None,
    materiality: Materiality,
    *,
    detector_sources: tuple[str, ...] = ("fact-diff",),
) -> AssessedFinding:
    return AssessedFinding(
        finding_id=finding_id,
        benefit_category=category,
        secondary_tags=(),
        change_type=change_type,
        old_value=old_value,
        new_value=new_value,
        old_evidence_ids=() if old_evidence_id is None else (old_evidence_id,),
        new_evidence_ids=() if new_evidence_id is None else (new_evidence_id,),
        affected_population=population,
        detector_sources=detector_sources,
        materiality=materiality,
        broker_impact="review sample",
        confidence=1.0,
        evidence_status=EvidenceStatus.COMPLETE,
        review_status=ReviewStatus.PROVISIONAL_MACHINE_ASSISTED,
    )


_FIXED_SAMPLE_FINDINGS = (
    _contract_finding(
        "sample-medical-premiums",
        "coverage",
        ChangeType.NUMERIC_CHANGED,
        "2025 medical premiums across plan, salary band, employment class, and coverage tier tables",
        "2026 medical premiums across plan, salary band, employment class, and coverage tier tables",
        "plan, salary band, employment class, coverage tier",
        "old-medical-premiums",
        "new-medical-premiums",
        Materiality.CRITICAL,
    ),
    _contract_finding(
        "sample-healthcare-fsa-limit",
        "funding",
        ChangeType.NUMERIC_CHANGED,
        "$3,300",
        "$3,400",
        "team member only",
        "old-healthcare-fsa",
        "new-healthcare-fsa",
        Materiality.MEDIUM,
    ),
    _contract_finding(
        "sample-dependent-care-fsa-limit",
        "funding",
        ChangeType.NUMERIC_CHANGED,
        "$5,000",
        "$7,500",
        "team member only",
        "old-dependent-care-fsa",
        "new-dependent-care-fsa",
        Materiality.MEDIUM,
    ),
    _contract_finding(
        "sample-fsa-carryover",
        "funding",
        ChangeType.NUMERIC_CHANGED,
        "$660",
        "$680",
        "team member only",
        "old-fsa-carryover",
        "new-fsa-carryover",
        Materiality.MEDIUM,
    ),
    _contract_finding(
        "sample-parking-transit-limit",
        "funding",
        ChangeType.NUMERIC_CHANGED,
        "$325 monthly parking and transit limit",
        "$340 monthly parking and transit limit",
        "team member only",
        "old-parking-transit",
        "new-parking-transit",
        Materiality.MEDIUM,
    ),
    _contract_finding(
        "sample-hsa-contribution-limits",
        "funding",
        ChangeType.NUMERIC_CHANGED,
        "Employee HSA contributions $3,800 individual and $7,550 family; employer funding $500/$1,000",
        "Employee HSA contributions $3,900 individual and $7,750 family; employer funding $500/$1,000",
        "team member only and all other coverage tiers",
        "old-hsa-contributions",
        "new-hsa-contributions",
        Materiality.HIGH,
    ),
    _contract_finding(
        "sample-carrum-health-added",
        "coverage",
        ChangeType.ADDED,
        None,
        "Carrum Health",
        "team member only",
        None,
        "new-carrum-health",
        Materiality.MEDIUM,
        detector_sources=("absence-search", "fact-diff", "positive-evidence"),
    ),
    _contract_finding(
        "sample-oshi-health-added",
        "coverage",
        ChangeType.ADDED,
        None,
        "Oshi Health",
        "team member only",
        None,
        "new-oshi-health",
        Materiality.MEDIUM,
        detector_sources=("absence-search", "fact-diff", "positive-evidence"),
    ),
    _contract_finding(
        "sample-vytlone-network-rename",
        "coverage",
        ChangeType.ENTITY_CHANGED,
        "MaxorPlus",
        "VytlOne, with stated network continuity",
        "team member only",
        "old-vytlone-network",
        "new-vytlone-network",
        Materiality.LOW,
    ),
    _contract_finding(
        "sample-no-cost-maintenance-medication",
        "coverage",
        ChangeType.ADDED,
        None,
        "maintenance medication provided at no cost under all plans",
        "team member only",
        None,
        "new-no-cost-maintenance",
        Materiality.MEDIUM,
        detector_sources=("absence-search", "fact-diff", "positive-evidence"),
    ),
    _contract_finding(
        "sample-medical-deductible-footnote-number",
        "coverage",
        ChangeType.QUALIFIER_CHANGED,
        "medical deductible footnote numbers with embedded/non-embedded meanings",
        "updated medical deductible footnote numbers with the same embedded/non-embedded meanings",
        "team member only",
        "old-medical-footnote",
        "new-medical-footnote",
        Materiality.LOW,
    ),
)

_MATCHED_FACT_FINDING = _contract_finding(
    "sample-matched-fact-addition",
    "coverage",
    ChangeType.ADDED,
    None,
    "New matched fact",
    "team member only",
    None,
    "new-matched-fact",
    Materiality.MEDIUM,
    detector_sources=("absence-search", "fact-diff", "positive-evidence"),
)

_MATCHED_FACT_GOLD = {
    "anchor_id": "matched-fact-addition",
    "category": "matched_fact_addition",
    "canonical_category": "coverage",
    "materiality": "medium",
    "old_value": None,
    "new_value": "New matched fact",
    "affected_population": "team member only",
    "old_pages": [],
    "new_pages": [22],
    "requires_old_absence_search": True,
    "absence_search_terms": [],
}

_FIXED_EVIDENCE_PAGES = {
    "old-medical-premiums": ("old", 18),
    "new-medical-premiums": ("new", 20),
    "old-healthcare-fsa": ("old", 4),
    "new-healthcare-fsa": ("new", 4),
    "old-dependent-care-fsa": ("old", 25),
    "new-dependent-care-fsa": ("new", 27),
    "old-fsa-carryover": ("old", 26),
    "new-fsa-carryover": ("new", 28),
    "old-parking-transit": ("old", 25),
    "new-parking-transit": ("new", 27),
    "old-hsa-contributions": ("old", 19),
    "new-hsa-contributions": ("new", 21),
    "old-matched-fact": ("old", 12),
    "new-carrum-health": ("new", 13),
    "new-oshi-health": ("new", 14),
    "old-vytlone-network": ("old", 9),
    "new-vytlone-network": ("new", 10),
    "new-no-cost-maintenance": ("new", 4),
    "new-matched-fact": ("new", 22),
    "old-medical-footnote": ("old", 8),
    "new-medical-footnote": ("new", 9),
}

_ABSENCE_ALIGNMENT_CONTEXT = {
    "sample-carrum-health-added": (
        "alignment-carrum",
        None,
        "section-carrum",
        AlignmentStatus.NEW_ONLY,
        ("carrum", "health"),
    ),
    "sample-oshi-health-added": (
        "alignment-oshi",
        None,
        "section-oshi",
        AlignmentStatus.NEW_ONLY,
        ("oshi", "health"),
    ),
    "sample-no-cost-maintenance-medication": (
        "alignment-maintenance-medication",
        None,
        "section-maintenance-medication",
        AlignmentStatus.NEW_ONLY,
        ("maintenance", "medication", "no cost"),
    ),
    "sample-matched-fact-addition": (
        "alignment-matched-fact",
        "section-old-matched-fact",
        "section-new-matched-fact",
        AlignmentStatus.MATCHED,
        (),
    ),
}


def sample_result_without_negative_control() -> tuple[AssessedFinding, ...]:
    return tuple(
        finding
        for finding in _FIXED_SAMPLE_FINDINGS
        if finding.finding_id != "sample-medical-deductible-footnote-number"
    )


def _sample_pipeline_result(
    findings: tuple[AssessedFinding, ...] = _FIXED_SAMPLE_FINDINGS,
    *,
    assessment_findings: tuple[AssessedFinding, ...] | None = None,
    packets: tuple[PacketResult, ...] = (),
    run_status: RunStatus = RunStatus.COMPLETE,
    verification_complete: bool = True,
    issues: tuple[VerificationIssue, ...] = (),
) -> PipelineResult:
    fixture_findings = (*_FIXED_SAMPLE_FINDINGS, _MATCHED_FACT_FINDING)
    old_evidence = tuple(
        EvidenceRef(
            evidence_id=evidence_id,
            source_filename="old.pdf",
            source_sha256="a" * 64,
            pdf_page=page,
            printed_page=None,
            section_path=(),
            excerpt="fixed benchmark evidence",
            extraction_method="text-block",
        )
        for evidence_id, (side, page) in _FIXED_EVIDENCE_PAGES.items()
        if side == "old"
    )
    new_evidence = tuple(
        EvidenceRef(
            evidence_id=evidence_id,
            source_filename="new.pdf",
            source_sha256="b" * 64,
            pdf_page=page,
            printed_page=None,
            section_path=(),
            excerpt="fixed benchmark evidence",
            extraction_method="text-block",
        )
        for evidence_id, (side, page) in _FIXED_EVIDENCE_PAGES.items()
        if side == "new"
    )
    new_sections = tuple(
        BenefitSection(
            section_id=section_id,
            heading=fixed_finding.new_value or "added benefit",
            category="coverage",
            parent_heading=None,
            page_start=_FIXED_EVIDENCE_PAGES[fixed_finding.new_evidence_ids[0]][1],
            page_end=_FIXED_EVIDENCE_PAGES[fixed_finding.new_evidence_ids[0]][1],
            fact_ids=(),
            evidence_ids=fixed_finding.new_evidence_ids,
            entity_names=(),
        )
        for fixed_finding in fixture_findings
        if fixed_finding.finding_id in _ABSENCE_ALIGNMENT_CONTEXT
        for _, _, section_id, _, _ in (_ABSENCE_ALIGNMENT_CONTEXT[fixed_finding.finding_id],)
    )
    old_sections = tuple(
        BenefitSection(
            section_id=section_id,
            heading="matched fact old section",
            category="coverage",
            parent_heading=None,
            page_start=12,
            page_end=12,
            fact_ids=(),
            evidence_ids=("old-matched-fact",),
            entity_names=(),
        )
        for _, section_id, _, status, _ in _ABSENCE_ALIGNMENT_CONTEXT.values()
        if section_id is not None and status is AlignmentStatus.MATCHED
    )
    old_inventory = _sample_inventory("old.pdf", "a" * 64, old_evidence, old_sections)
    new_inventory = _sample_inventory("new.pdf", "b" * 64, new_evidence, new_sections)
    alignments = tuple(
        SectionAlignment(
            alignment_id=alignment_id,
            old_section_id=old_section_id,
            new_section_id=new_section_id,
            score=1.0,
            status=status,
            absence_search_terms=search_terms,
        )
        for alignment_id, old_section_id, new_section_id, status, search_terms in _ABSENCE_ALIGNMENT_CONTEXT.values()
    )
    verification = VerificationResult(
        findings=findings,
        issues=issues,
        coverage=CoverageLedger(
            source_pages=(1,),
            processed_pages=(1,),
            section_ids=(),
            aligned_section_ids=(),
            candidate_ids=tuple(finding.finding_id for finding in findings),
            assessed_candidate_ids=tuple(finding.finding_id for finding in findings),
            packet_ids=("fixed-packet",),
        ),
        complete=verification_complete,
    )
    assessment = AssessmentBatch(
        packets=packets,
        findings=findings if assessment_findings is None else assessment_findings,
        complete=True,
    )
    return PipelineResult(
        request=ComparisonRequest(
            old="old.pdf",
            new="new.pdf",
            output="output",
            classification=DataClassification.APPROVED_INTERNAL,
            model="gemini-3.5-flash",
        ),
        run_status=run_status,
        stage_order=(),
        stages=(),
        old_inventory=old_inventory,
        new_inventory=new_inventory,
        alignments=alignments,
        candidates=tuple(findings),
        assessment=assessment,
        verification=verification,
        metadata={},
    )


def _sample_inventory(
    filename: str,
    digest: str,
    evidence: tuple[EvidenceRef, ...],
    sections: tuple[BenefitSection, ...] = (),
) -> DocumentInventory:
    page = PageArtifact(
        pdf_page=1,
        printed_page=None,
        blocks=(),
        tables=(),
        extraction_status=ExtractionStatus.TEXT,
    )
    document = DocumentArtifact(
        source_path=filename,
        source_filename=filename,
        source_sha256=digest,
        page_count=1,
        pages=(page,),
        complete=True,
    )
    return DocumentInventory(document=document, sections=sections, facts=(), evidence=evidence)


def test_contract_absence_provenance_matches_and_forged_marker_fails(
    gold: Mapping[str, Any],
) -> None:
    added = next(
        item for item in _FIXED_SAMPLE_FINDINGS if item.finding_id == "sample-carrum-health-added"
    )
    valid = score_against_gold(_sample_pipeline_result((added,)), gold)
    forged = added.model_copy(update={"detector_sources": ("fact-diff",)})
    invalid = score_against_gold(_sample_pipeline_result((forged,)), gold)
    no_candidate_provenance = score_against_gold(
        _sample_pipeline_result((added,)).model_copy(update={"candidates": ()}), gold
    )

    assert "carrum-health-added" in valid.matched_anchor_ids
    assert "carrum-health-added" not in invalid.matched_anchor_ids
    assert "carrum-health-added" not in no_candidate_provenance.matched_anchor_ids


def test_absence_marker_without_pipeline_candidate_context_does_not_match(
    gold: Mapping[str, Any],
) -> None:
    added = next(
        item for item in _FIXED_SAMPLE_FINDINGS if item.finding_id == "sample-carrum-health-added"
    )
    assessment = AssessmentBatch(packets=(), findings=(added,), complete=False)

    batch_metrics = score_against_gold(assessment, gold)
    tuple_metrics = score_against_gold((added,), gold)

    assert batch_metrics.gate_failed is True
    assert tuple_metrics.gate_failed is True
    assert batch_metrics.recall == {}
    assert tuple_metrics.recall == {}


def test_scorer_rejects_non_verification_input_shapes_as_incomplete(
    gold: Mapping[str, Any],
) -> None:
    finding = next(
        item for item in _FIXED_SAMPLE_FINDINGS if item.finding_id == "sample-medical-premiums"
    )
    assessment = AssessmentBatch(packets=(), findings=(finding,), complete=False)

    for value in (assessment, (finding,), [finding]):
        metrics = score_against_gold(value, gold)
        assert metrics.gate_failed is True
        assert metrics.gate_reason is not None
        assert "PipelineResult or VerificationResult" in metrics.gate_reason
        assert metrics.recall == {}


def test_absence_candidate_requires_matching_structure_and_search_alignment(
    gold: Mapping[str, Any],
) -> None:
    added = next(
        item for item in _FIXED_SAMPLE_FINDINGS if item.finding_id == "sample-carrum-health-added"
    )
    wrong_candidate = added.model_copy(update={"benefit_category": "funding"})
    wrong_structure = _sample_pipeline_result((added,)).model_copy(
        update={"candidates": (wrong_candidate,)}
    )
    wrong_terms = _sample_pipeline_result((added,)).model_copy(
        update={
            "alignments": tuple(
                alignment.model_copy(update={"absence_search_terms": ("unrelated",)})
                for alignment in _sample_pipeline_result((added,)).alignments
            )
        }
    )

    assert "carrum-health-added" not in score_against_gold(wrong_structure, gold).matched_anchor_ids
    assert "carrum-health-added" not in score_against_gold(wrong_terms, gold).matched_anchor_ids


def test_low_packet_warning_on_accepted_finding_is_not_unsupported(
    gold: Mapping[str, Any],
) -> None:
    accepted = next(
        finding
        for finding in _FIXED_SAMPLE_FINDINGS
        if finding.finding_id == "sample-hsa-contribution-limits"
    )
    packet = PacketResult(
        packet_id="fixed-packet",
        complete=True,
        findings=(accepted,),
        error_code=None,
        warnings=("schema_repair_attempted",),
        session_id="fixed-session",
    )
    result = _sample_pipeline_result(
        (accepted,),
        packets=(packet,),
        issues=(
            VerificationIssue(
                code="packet_warning",
                finding_id=accepted.finding_id,
                severity=Materiality.LOW,
                message="assessment packet fixed-packet warning: schema_repair_attempted",
            ),
        ),
    )

    metrics = score_against_gold(result, gold)

    assert metrics.unsupported_reported["critical"] == 0
    assert metrics.unsupported_reported["high"] == 0
    assert metrics.unsupported_reported["medium"] == 0
    assert metrics.unsupported_reported["low"] == 0


def test_matched_fact_addition_allows_empty_alignment_search_terms() -> None:
    metrics = score_against_gold(
        _sample_pipeline_result((_MATCHED_FACT_FINDING,)),
        {"anchors": (_MATCHED_FACT_GOLD,)},
    )

    assert "matched-fact-addition" in metrics.matched_anchor_ids


def test_matched_fact_addition_requires_fact_diff_and_local_evidence() -> None:
    no_fact_diff = _MATCHED_FACT_FINDING.model_copy(
        update={"detector_sources": ("absence-search", "positive-evidence")}
    )
    wrong_evidence = _MATCHED_FACT_FINDING.model_copy(
        update={"new_evidence_ids": ("new-unrelated-fact",)}
    )
    for finding in (no_fact_diff, wrong_evidence):
        metrics = score_against_gold(
            _sample_pipeline_result((finding,)),
            {"anchors": (_MATCHED_FACT_GOLD,)},
        )
        assert "matched-fact-addition" not in metrics.matched_anchor_ids


def test_claimed_population_may_be_narrower_than_candidate_but_not_disjoint(
    gold: Mapping[str, Any],
) -> None:
    claimed = next(
        finding
        for finding in _FIXED_SAMPLE_FINDINGS
        if finding.finding_id == "sample-carrum-health-added"
    )
    broader_candidate = claimed.model_copy(
        update={"affected_population": "team member only and eligible dependents"}
    )
    disjoint_candidate = claimed.model_copy(update={"affected_population": "spouse only"})
    narrower_result = _sample_pipeline_result((claimed,)).model_copy(
        update={"candidates": (broader_candidate,)}
    )
    disjoint_result = _sample_pipeline_result((claimed,)).model_copy(
        update={"candidates": (disjoint_candidate,)}
    )

    assert "carrum-health-added" in score_against_gold(narrower_result, gold).matched_anchor_ids
    assert "carrum-health-added" not in score_against_gold(disjoint_result, gold).matched_anchor_ids


def test_scorer_returns_gate_failed_metrics_for_incomplete_pipeline_or_verification(
    gold: Mapping[str, Any],
) -> None:
    incomplete_pipeline = _sample_pipeline_result(verification_complete=False)
    rejected_finding = next(
        finding
        for finding in _FIXED_SAMPLE_FINDINGS
        if finding.finding_id == "sample-hsa-contribution-limits"
    )
    rejected_issue = VerificationIssue(
        code="unsupported_claim",
        finding_id=rejected_finding.finding_id,
        severity=rejected_finding.materiality,
        message="verifier rejected high-severity claim",
    )
    incomplete_verification = incomplete_pipeline.verification
    assert incomplete_verification is not None
    incomplete_verification = incomplete_verification.model_copy(
        update={"issues": (rejected_issue,)}
    )

    pipeline_metrics = score_against_gold(incomplete_pipeline, gold)
    verification_metrics = score_against_gold(incomplete_verification, gold)

    assert pipeline_metrics.gate_failed is True
    assert pipeline_metrics.recall == {}
    assert verification_metrics.gate_failed is True
    assert verification_metrics.recall == {}
    assert verification_metrics.rejected_issue_ids == (rejected_issue.finding_id,)
    assert verification_metrics.rejected_issue_messages == (rejected_issue.message,)


def test_complete_verification_result_remains_a_valid_scoring_input(
    gold: Mapping[str, Any],
) -> None:
    finding = next(
        item for item in _FIXED_SAMPLE_FINDINGS if item.finding_id == "sample-healthcare-fsa-limit"
    )
    anchor = dict(
        next(item for item in gold["anchors"] if item["anchor_id"] == "healthcare-fsa-limit")
    )
    anchor["old_pages"] = []
    anchor["new_pages"] = []
    verification = _sample_pipeline_result((finding,)).verification
    assert verification is not None

    metrics = score_against_gold(verification, {"anchors": (anchor,)})

    assert metrics.gate_failed is False
    assert metrics.matched_anchor_ids == ("healthcare-fsa-limit",)


def test_fixed_fixture_is_independent_from_gold_and_missing_finding_drops_recall(
    gold: Mapping[str, Any],
) -> None:
    weakened_gold = json.loads(json.dumps(gold))
    next(item for item in weakened_gold["anchors"] if item["anchor_id"] == "healthcare-fsa-limit")[
        "new_value"
    ] = "$3,401"
    weakened_metrics = score_against_gold(_sample_pipeline_result(), weakened_gold)
    missing_findings = tuple(
        finding
        for finding in _FIXED_SAMPLE_FINDINGS
        if finding.finding_id != "sample-healthcare-fsa-limit"
    )
    missing_metrics = score_against_gold(_sample_pipeline_result(missing_findings), gold)

    assert weakened_metrics.recall["medium"] < 0.95
    assert missing_metrics.recall["medium"] < 0.95


def test_category_alias_matches_taxonomy_and_wrong_category_is_rejected(
    gold: Mapping[str, Any],
) -> None:
    medical = next(
        finding
        for finding in _FIXED_SAMPLE_FINDINGS
        if finding.finding_id == "sample-medical-premiums"
    )
    matching = score_against_gold(_sample_pipeline_result((medical,)), gold)
    mismatched = medical.model_copy(update={"benefit_category": "funding"})
    rejected = score_against_gold(_sample_pipeline_result((mismatched,)), gold)

    assert "medical-premiums" in matching.matched_anchor_ids
    assert "medical-premiums" not in rejected.matched_anchor_ids


def test_negative_control_is_forbidden_and_not_a_recall_target(
    gold: Mapping[str, Any],
) -> None:
    footnote = next(
        finding
        for finding in _FIXED_SAMPLE_FINDINGS
        if finding.finding_id == "sample-medical-deductible-footnote-number"
    )
    violation = score_against_gold(_sample_pipeline_result((footnote,)), gold)
    clean = score_against_gold(
        _sample_pipeline_result(
            tuple(
                finding
                for finding in _FIXED_SAMPLE_FINDINGS
                if finding.finding_id != footnote.finding_id
            )
        ),
        gold,
    )

    assert violation.negative_control_violations == (footnote.finding_id,)
    assert violation.unsupported_reported["low"] == 1
    assert violation.recall.get("low", 0.0) == 0.0
    assert "medical-deductible-footnote-number" not in violation.matched_anchor_ids
    assert clean.negative_control_violations == ()


def _score_live_result(result: PipelineResult, gold: Mapping[str, Any]) -> BenchmarkMetrics:
    if result.run_status is not RunStatus.COMPLETE:
        diagnostics = result.metadata.get("failures", ())
        raise AssertionError(
            f"live gate requires complete run, got {result.run_status.value}; diagnostics={diagnostics}"
        )
    if result.verification is None or not result.verification.complete:
        issues = () if result.verification is None else result.verification.issues
        raise AssertionError(f"live gate requires complete verification; issues={issues}")
    return score_against_gold(result, gold)


def test_live_gate_rejects_warnings_and_incomplete_verification(
    gold: Mapping[str, Any],
) -> None:
    warning_result = _sample_pipeline_result(run_status=RunStatus.COMPLETE_WITH_WARNINGS)
    incomplete_result = _sample_pipeline_result(verification_complete=False)

    with pytest.raises(AssertionError, match="complete run"):
        _score_live_result(warning_result, gold)
    with pytest.raises(AssertionError, match="complete verification"):
        _score_live_result(incomplete_result, gold)


def test_scoring_uses_verified_findings_not_raw_assessment_output(
    gold: Mapping[str, Any],
) -> None:
    result = _sample_pipeline_result(
        findings=(),
        assessment_findings=sample_result_without_negative_control(),
    )

    metrics = score_against_gold(result, gold)

    assert metrics.matched_anchor_ids == ()


def test_live_gate_counts_verifier_rejected_claim_as_unsupported(
    gold: Mapping[str, Any],
) -> None:
    rejected = next(
        finding
        for finding in _FIXED_SAMPLE_FINDINGS
        if finding.finding_id == "sample-hsa-contribution-limits"
    )
    result = _sample_pipeline_result(
        findings=(),
        verification_complete=False,
        issues=(
            VerificationIssue(
                code="unsupported_claim",
                finding_id=rejected.finding_id,
                severity=rejected.materiality,
                message="verifier rejected claim",
            ),
        ),
    )
    metrics = score_against_gold(result, gold)

    assert metrics.unsupported_reported["high"] == 1
    with pytest.raises(AssertionError, match="complete verification"):
        _score_live_result(result, gold)
