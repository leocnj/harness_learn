from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from benefits_compare.align import align_inventories
from benefits_compare.contracts import (
    ComparisonRequest,
    DataClassification,
    PipelineResult,
    RunStatus,
)
from benefits_compare.diff import detect_changes
from benefits_compare.evaluation import evaluate_recall, load_benchmark_gold
from benefits_compare.ingest import extract_pdf
from benefits_compare.inventory import build_inventory
from benefits_compare.openrouter import OpenRouterRunner
from benefits_compare.pipeline import run_comparison
from benefits_compare.settings import HarnessSettings

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_ROOT = REPO_ROOT / "tests" / "fixtures"
GOLD_PATH = REPO_ROOT / "benchmarks" / "mock-old-national-2025-2026" / "gold.json"
OLD_FIXTURE = FIXTURE_ROOT / "mock_old.pdf"
NEW_FIXTURE = FIXTURE_ROOT / "mock_new.pdf"


def test_compact_fixtures_extract_with_complete_page_coverage() -> None:
    old = extract_pdf(OLD_FIXTURE)
    new = extract_pdf(NEW_FIXTURE)

    assert old.page_count == new.page_count == 3
    assert old.complete is True
    assert new.complete is True
    assert tuple(page.pdf_page for page in old.pages) == (1, 2, 3)
    assert tuple(page.pdf_page for page in new.pages) == (1, 2, 3)
    assert old.source_sha256 == hashlib.sha256(OLD_FIXTURE.read_bytes()).hexdigest()
    assert new.source_sha256 == hashlib.sha256(NEW_FIXTURE.read_bytes()).hexdigest()
    assert old.pages[1].tables
    assert new.pages[1].tables


def test_compact_fixture_inventory_aligns_and_emits_known_changes() -> None:
    old_inventory = build_inventory(extract_pdf(OLD_FIXTURE))
    new_inventory = build_inventory(extract_pdf(NEW_FIXTURE))
    alignments = tuple(align_inventories(old_inventory, new_inventory))
    candidates = tuple(detect_changes(old_inventory, new_inventory, alignments))

    assert alignments
    assert candidates
    assert any(
        candidate.old_value == "$235" and candidate.new_value == "$238"
        for candidate in candidates
    )
    assert any(
        "3,800" in (candidate.old_value or "")
        and "3,900" in (candidate.new_value or "")
        for candidate in candidates
    )


def test_compact_gold_is_fixture_scoped_and_provisional() -> None:
    gold = load_benchmark_gold(GOLD_PATH)
    manifest = gold.fixture_manifest

    assert gold.schema_version == 2
    assert gold.review_status == "provisional_machine_assisted"
    assert manifest == "tests/fixtures/mock_benefits_pages.json"
    assert gold.fixture_hashes == {
        "old": hashlib.sha256(OLD_FIXTURE.read_bytes()).hexdigest(),
        "new": hashlib.sha256(NEW_FIXTURE.read_bytes()).hexdigest(),
    }
    assert all(
        all(1 <= page <= 3 for page in (*anchor.fixture_old_pages, *anchor.fixture_new_pages))
        for anchor in gold.anchors
    )


def test_provisional_gold_is_not_business_recall_without_sme_review() -> None:
    gold = load_benchmark_gold(GOLD_PATH)
    result = PipelineResult(
        request=ComparisonRequest(
            old=str(OLD_FIXTURE),
            new=str(NEW_FIXTURE),
            output="offline-output",
            classification=DataClassification.PUBLIC,
            model="offline-model",
        ),
        run_status=RunStatus.INCOMPLETE,
        stage_order=(),
        stages=(),
        old_inventory=None,
        new_inventory=None,
        alignments=(),
        candidates=(),
        assessment=None,
        verification=None,
        metadata={"input_hashes": gold.fixture_hashes},
    )
    metrics = evaluate_recall(
        result,
        gold,
        expected_input_hashes=gold.fixture_hashes,
    )

    assert metrics.valid is False
    assert metrics.recall_by_materiality == {}
    assert "run_status_incomplete" in metrics.gate_reasons
    assert gold.review_status != "sme_reviewed"


@pytest.mark.live_openrouter
def test_live_mock_comparison_is_opt_in(tmp_path: Path) -> None:
    if not os.environ.get("OPENROUTER_API_KEY") or not os.environ.get(
        "BENEFITS_COMPARE_OPENROUTER_MODEL"
    ):
        pytest.skip("OPENROUTER_API_KEY and BENEFITS_COMPARE_OPENROUTER_MODEL are required")

    settings = HarnessSettings.from_env()
    request = ComparisonRequest(
        old=str(OLD_FIXTURE),
        new=str(NEW_FIXTURE),
        output=str(tmp_path / "comparison"),
        classification=DataClassification.PUBLIC,
        model=settings.openrouter_model,
    )
    result = run_comparison(request, OpenRouterRunner(settings), settings)

    if result.run_status is not RunStatus.COMPLETE:
        failures = result.metadata.get("failures")
        assert isinstance(failures, list) and failures
        return

    gold = load_benchmark_gold(GOLD_PATH)
    metrics = evaluate_recall(
        result,
        gold,
        expected_input_hashes={
            "old": hashlib.sha256(OLD_FIXTURE.read_bytes()).hexdigest(),
            "new": hashlib.sha256(NEW_FIXTURE.read_bytes()).hexdigest(),
        },
        require_sme_review=False,
    )
    assert metrics.valid is True
    assert metrics.review_status == "provisional_machine_assisted"
