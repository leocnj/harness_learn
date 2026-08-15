from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from benefits_compare.contracts import ExtractionStatus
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


def _pages(value: Any, key: str) -> set[int]:
    raw = _value(value, key, ())
    if raw is None:
        return set()
    return {int(page) for page in raw}


def _evidence_pages(finding: Any, side: str) -> set[int]:
    explicit = _pages(finding, f"{side}_pages")
    if explicit:
        return explicit
    raw = _value(finding, f"{side}_evidence_pages", ())
    if raw:
        return {int(page) for page in raw}
    return set()


def _is_supported(finding: Any) -> bool:
    supported = _value(finding, "supported", None)
    if supported is not None:
        return bool(supported)
    return _text(_value(finding, "evidence_status", "missing")) == "complete"


def _finding_matches(finding: Any, anchor: Mapping[str, Any]) -> bool:
    if _normalized(_value(finding, "benefit_category")) != _normalized(anchor["category"]):
        return False
    if _signature(_value(finding, "old_value")) != _signature(anchor.get("old_value")):
        return False
    if _signature(_value(finding, "new_value")) != _signature(anchor.get("new_value")):
        return False

    expected_population = _population_signature(anchor["affected_population"])
    actual_population = _population_signature(_value(finding, "affected_population"))
    if not expected_population.issubset(actual_population):
        return False

    old_pages = set(anchor.get("old_pages", ()))
    new_pages = set(anchor.get("new_pages", ()))
    if old_pages and not old_pages.intersection(_evidence_pages(finding, "old")):
        return False
    if new_pages and not new_pages.intersection(_evidence_pages(finding, "new")):
        return False
    return not anchor.get("requires_old_absence_search") or bool(
        _value(finding, "old_absence_search", False)
    )


def _findings(result: Any) -> tuple[Any, ...]:
    if isinstance(result, Mapping):
        for key in ("findings", "verified_findings"):
            if key in result:
                return tuple(result[key])
        return ()
    for key in ("findings", "verified_findings"):
        value = getattr(result, key, None)
        if value is not None:
            return tuple(value)
    return tuple(result) if isinstance(result, Iterable) else ()


def score_against_gold(sample_result: Any, gold: Mapping[str, Any]) -> BenchmarkMetrics:
    """Score findings deterministically against one-to-one provisional anchors."""

    anchors = tuple(gold["anchors"])
    findings = _findings(sample_result)
    used_findings: set[int] = set()
    matched: list[str] = []
    matched_by_materiality: dict[str, int] = {}
    totals_by_materiality: dict[str, int] = {}

    for anchor in anchors:
        materiality = str(anchor["materiality"])
        totals_by_materiality[materiality] = totals_by_materiality.get(materiality, 0) + 1
        for index, finding in enumerate(findings):
            if index in used_findings or not _finding_matches(finding, anchor):
                continue
            used_findings.add(index)
            matched.append(str(anchor["anchor_id"]))
            matched_by_materiality[materiality] = matched_by_materiality.get(materiality, 0) + 1
            break

    recall = {
        materiality: matched_by_materiality.get(materiality, 0) / total
        for materiality, total in totals_by_materiality.items()
    }
    unsupported: dict[str, int] = {}
    for finding in findings:
        if _is_supported(finding):
            continue
        materiality = _text(_value(finding, "materiality", "unknown"))
        unsupported[materiality] = unsupported.get(materiality, 0) + 1

    extras = tuple(
        str(_value(finding, "finding_id", f"finding-{index}"))
        for index, finding in enumerate(findings)
        if index not in used_findings
    )
    return BenchmarkMetrics(
        recall=recall,
        unsupported_reported={
            materiality: unsupported.get(materiality, 0)
            for materiality in ("critical", "high", "medium", "low")
        },
        matched_anchor_ids=tuple(matched),
        extras=extras,
    )


@pytest.fixture
def gold() -> dict[str, Any]:
    return json.loads(GOLD_PATH.read_text(encoding="utf-8"))


def _sample_finding(anchor: Mapping[str, Any], index: int) -> dict[str, Any]:
    return {
        "finding_id": f"sample-{index}",
        "benefit_category": anchor["category"],
        "old_value": anchor["old_value"],
        "new_value": anchor["new_value"],
        "affected_population": anchor["affected_population"],
        "materiality": anchor["materiality"],
        "evidence_status": "complete",
        "supported": True,
        "old_pages": anchor.get("old_pages", ()),
        "new_pages": anchor.get("new_pages", ()),
        "old_absence_search": anchor.get("requires_old_absence_search", False),
    }


@pytest.fixture
def sample_result(gold: Mapping[str, Any]) -> tuple[dict[str, Any], ...]:
    return tuple(
        _sample_finding(anchor, index)
        for index, anchor in enumerate(gold["anchors"])
        if not anchor.get("negative_control", False)
    )


def test_gold_recall_gates(sample_result: Any, gold: Mapping[str, Any]) -> None:
    metrics = score_against_gold(sample_result, gold)

    assert metrics.recall["critical"] == 1.0
    assert metrics.recall["high"] == 1.0
    assert metrics.recall["medium"] >= 0.95
    assert metrics.unsupported_reported["critical"] == 0
    assert metrics.unsupported_reported["high"] == 0


def test_extras_are_review_burden_not_false_recall(gold: Mapping[str, Any]) -> None:
    expected = [
        _sample_finding(anchor, index)
        for index, anchor in enumerate(gold["anchors"])
        if not anchor.get("negative_control", False)
    ]
    expected.append(
        {
            "finding_id": "extra-review-item",
            "benefit_category": "unseeded-category",
            "old_value": "old",
            "new_value": "new",
            "affected_population": "team member only",
            "materiality": "low",
            "evidence_status": "complete",
            "supported": True,
        }
    )

    metrics = score_against_gold(tuple(expected), gold)

    assert metrics.recall["high"] == 1.0
    assert metrics.review_burden == 1
    assert metrics.extras == ("extra-review-item",)


def test_score_requires_value_population_and_page_overlap(
    gold: Mapping[str, Any],
) -> None:
    anchor = next(item for item in gold["anchors"] if item["anchor_id"] == "healthcare-fsa-limit")
    wrong = _sample_finding(anchor, 1)
    wrong["new_value"] = "$3,500"
    wrong["affected_population"] = "spouse"
    wrong["new_pages"] = (999,)

    metrics = score_against_gold((wrong,), gold)

    assert metrics.recall["medium"] == 0.0
    assert metrics.extras == ("sample-1",)


def test_gold_is_provisional_until_sme_review(gold: Mapping[str, Any]) -> None:
    assert gold["review_status"] == "provisional_machine_assisted"
    assert "insurance SME" in gold["sme_caveat"]
    assert {item["review_status"] for item in gold["anchors"]} == {
        "provisional_machine_assisted"
    }


def _sample_paths_or_skip() -> tuple[Path, Path]:
    missing = [str(path.relative_to(REPO_ROOT)) for path in (OLD_PDF, NEW_PDF) if not path.is_file()]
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
    from benefits_compare.contracts import ComparisonRequest, DataClassification, RunStatus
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

    if result.run_status is RunStatus.INCOMPLETE:
        diagnostics = result.metadata.get("failures", ())
        assert diagnostics or any(stage.error_code for stage in result.stages)
        pytest.fail(f"live comparison incomplete: {diagnostics}")
    assert result.assessment is not None
    metrics = score_against_gold(result.assessment, gold)
    assert metrics.recall["critical"] == 1.0
    assert metrics.recall["high"] == 1.0
    assert metrics.recall["medium"] >= 0.95
    assert metrics.unsupported_reported["critical"] == 0
    assert metrics.unsupported_reported["high"] == 0
