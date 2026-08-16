from __future__ import annotations

from benefits_compare.contracts import (
    AssessedFinding,
    AssessmentBatch,
    ComparisonRequest,
    CoverageLedger,
    DataClassification,
    DocumentArtifact,
    DocumentInventory,
    EvidenceRef,
    EvidenceStatus,
    ExtractionStatus,
    Materiality,
    PageArtifact,
    PipelineResult,
    ReviewStatus,
    RunStatus,
    VerificationIssue,
    VerificationResult,
)
from benefits_compare.evaluation import BenchmarkGold, evaluate_recall

HASHES = {"old": "a" * 64, "new": "b" * 64}


def provisional_gold() -> BenchmarkGold:
    return BenchmarkGold.model_validate(
        {
            "benchmark_id": "fixture-benchmark",
            "schema_version": 2,
            "review_status": "provisional_machine_assisted",
            "fixture_hashes": HASHES,
            "anchors": [
                {
                    "anchor_id": "one",
                    "category": "funding",
                    "materiality": "medium",
                    "old_value": "$1",
                    "new_value": "$2",
                    "affected_population": "team member only",
                    "fixture_old_pages": [1],
                    "fixture_new_pages": [1],
                }
            ],
        }
    )


def sme_gold() -> BenchmarkGold:
    return BenchmarkGold.model_validate(
        {
            "benchmark_id": "fixture-benchmark",
            "schema_version": 2,
            "review_status": "sme_reviewed",
            "fixture_hashes": HASHES,
            "anchors": [
                {
                    "anchor_id": "healthcare-fsa-limit",
                    "category": "funding",
                    "materiality": "medium",
                    "old_value": "$1",
                    "new_value": "$2",
                    "affected_population": "team member only",
                    "fixture_old_pages": [1],
                    "fixture_new_pages": [1],
                },
                {
                    "anchor_id": "dependent-care-fsa-limit",
                    "category": "funding",
                    "materiality": "medium",
                    "old_value": "$3",
                    "new_value": "$4",
                    "affected_population": "team member only",
                    "fixture_old_pages": [1],
                    "fixture_new_pages": [1],
                },
                {
                    "anchor_id": "parking-transit-limit",
                    "category": "funding",
                    "materiality": "medium",
                    "old_value": "$5",
                    "new_value": "$6",
                    "affected_population": "team member only",
                    "fixture_old_pages": [1],
                    "fixture_new_pages": [1],
                },
            ],
        }
    )


def incomplete_result() -> PipelineResult:
    return _pipeline_result((), run_status=RunStatus.INCOMPLETE, verification_complete=False)


def complete_result_with_one_medium_miss() -> PipelineResult:
    findings = (
        _finding("finding-one", "$1", "$2", "old-one", "new-one"),
        _finding("finding-two", "$3", "$4", "old-two", "new-two"),
    )
    return _pipeline_result(findings)


def _finding(
    finding_id: str,
    old_value: str,
    new_value: str,
    old_evidence_id: str,
    new_evidence_id: str,
) -> AssessedFinding:
    return AssessedFinding(
        finding_id=finding_id,
        benefit_category="funding",
        change_type="numeric_changed",
        old_value=old_value,
        new_value=new_value,
        old_evidence_ids=(old_evidence_id,),
        new_evidence_ids=(new_evidence_id,),
        affected_population="team member only",
        detector_sources=("fact-diff",),
        materiality=Materiality.MEDIUM,
        broker_impact="review",
        confidence=1.0,
        evidence_status=EvidenceStatus.COMPLETE,
        review_status=ReviewStatus.PROVISIONAL_MACHINE_ASSISTED,
    )


def _pipeline_result(
    findings: tuple[AssessedFinding, ...],
    *,
    run_status: RunStatus = RunStatus.COMPLETE,
    verification_complete: bool = True,
) -> PipelineResult:
    old_evidence = tuple(
        EvidenceRef(
            evidence_id=f"old-{suffix}",
            source_filename="old-document",
            source_sha256=HASHES["old"],
            pdf_page=1,
            printed_page=None,
            section_path=("Funding",),
            excerpt="fixture evidence",
            extraction_method="text-block",
        )
        for suffix in ("one", "two", "three")
    )
    new_evidence = tuple(
        EvidenceRef(
            evidence_id=f"new-{suffix}",
            source_filename="new-document",
            source_sha256=HASHES["new"],
            pdf_page=1,
            printed_page=None,
            section_path=("Funding",),
            excerpt="fixture evidence",
            extraction_method="text-block",
        )
        for suffix in ("one", "two", "three")
    )
    old_inventory = DocumentInventory(
        document=DocumentArtifact(
            source_path="old-document",
            source_filename="old-document",
            source_sha256=HASHES["old"],
            page_count=1,
            pages=(
                PageArtifact(
                    pdf_page=1,
                    printed_page=None,
                    blocks=(),
                    tables=(),
                    extraction_status=ExtractionStatus.TEXT,
                ),
            ),
            complete=True,
        ),
        sections=(),
        facts=(),
        evidence=old_evidence,
    )
    new_inventory = old_inventory.model_copy(
        deep=True,
        update={
            "document": old_inventory.document.model_copy(
                update={
                    "source_path": "new-document",
                    "source_filename": "new-document",
                    "source_sha256": HASHES["new"],
                }
            ),
            "evidence": new_evidence,
        },
    )
    verification = VerificationResult(
        findings=findings,
        issues=(),
        coverage=CoverageLedger(
            source_pages=(1,),
            processed_pages=(1,),
            section_ids=(),
            aligned_section_ids=(),
            candidate_ids=tuple(item.finding_id for item in findings),
            assessed_candidate_ids=tuple(item.finding_id for item in findings),
            packet_ids=("packet-1",),
        ),
        complete=verification_complete,
    )
    request = ComparisonRequest(
        old="old-document",
        new="new-document",
        output="output",
        classification=DataClassification.PUBLIC,
        model="vendor/model",
    )
    return PipelineResult(
        request=request,
        run_status=run_status,
        stage_order=(),
        stages=(),
        old_inventory=old_inventory,
        new_inventory=new_inventory,
        alignments=(),
        candidates=(),
        assessment=AssessmentBatch(packets=(), findings=findings, complete=True),
        verification=verification,
        metadata={"input_hashes": HASHES},
    )


def test_incomplete_or_unreviewed_input_has_no_recall() -> None:
    metrics = evaluate_recall(
        incomplete_result(), provisional_gold(), expected_input_hashes=HASHES
    )

    assert metrics.valid is False
    assert metrics.recall_by_materiality == {}
    assert "run_status_incomplete" in metrics.gate_reasons
    assert "gold_not_sme_reviewed" in metrics.gate_reasons


def test_valid_score_exposes_numerator_denominator_and_misses() -> None:
    metrics = evaluate_recall(
        complete_result_with_one_medium_miss(), sme_gold(), expected_input_hashes=HASHES
    )

    assert metrics.valid is True
    assert metrics.numerator_by_materiality["medium"] == 2
    assert metrics.denominator_by_materiality["medium"] == 3
    assert metrics.recall_by_materiality["medium"] == 2 / 3
    assert metrics.missed_anchor_ids == ("parking-transit-limit",)


def test_duplicate_finding_copy_cannot_inflate_recall() -> None:
    finding = _finding("finding-one", "$1", "$2", "old-one", "new-one")
    metrics = evaluate_recall(
        _pipeline_result((finding, finding)), sme_gold(), expected_input_hashes=HASHES
    )

    assert metrics.numerator_by_materiality["medium"] == 1
    assert metrics.denominator_by_materiality["medium"] == 3
    assert metrics.extras == ("finding-one",)


def test_duplicate_gold_ids_invalidate_without_denominator() -> None:
    gold = sme_gold().model_copy(
        update={"anchors": (sme_gold().anchors[0], sme_gold().anchors[0])}
    )

    metrics = evaluate_recall(
        complete_result_with_one_medium_miss(), gold, expected_input_hashes=HASHES
    )

    assert metrics.valid is False
    assert "duplicate_anchor_id" in metrics.gate_reasons
    assert metrics.denominator_by_materiality == {}


def test_mismatched_fixture_hash_invalidates_without_recall() -> None:
    gold = sme_gold().model_copy(update={"fixture_hashes": {"old": "wrong", "new": "wrong"}})

    metrics = evaluate_recall(
        complete_result_with_one_medium_miss(), gold, expected_input_hashes=HASHES
    )

    assert metrics.valid is False
    assert "fixture_manifest_hash_mismatch" in metrics.gate_reasons
    assert metrics.recall_by_materiality == {}


def test_rejected_finding_cannot_satisfy_an_anchor() -> None:
    result = complete_result_with_one_medium_miss()
    assert result.verification is not None
    verification = result.verification.model_copy(
        update={
            "issues": (
                VerificationIssue(
                    code="unsupported_evidence",
                    finding_id="finding-one",
                    severity=Materiality.HIGH,
                    message="finding rejected",
                ),
            )
        }
    )
    result = result.model_copy(update={"verification": verification})

    metrics = evaluate_recall(result, sme_gold(), expected_input_hashes=HASHES)

    assert metrics.valid is True
    assert metrics.rejected_finding_ids == ("finding-one",)
    assert "healthcare-fsa-limit" in metrics.missed_anchor_ids


def test_negative_control_violation_is_not_a_recall_anchor() -> None:
    gold = sme_gold().model_copy(
        update={
            "anchors": (
                sme_gold().anchors[0].model_copy(
                    update={"negative_control": True}
                ),
            )
        }
    )
    finding = _finding("control-finding", "$1", "$2", "old-one", "new-one")

    metrics = evaluate_recall(_pipeline_result((finding,)), gold, expected_input_hashes=HASHES)

    assert metrics.valid is True
    assert metrics.denominator_by_materiality == {}
    assert metrics.negative_control_violations == ("control-finding",)


def test_complete_with_warnings_has_no_recall() -> None:
    result = _pipeline_result(
        (_finding("finding-one", "$1", "$2", "old-one", "new-one"),),
        run_status=RunStatus.COMPLETE_WITH_WARNINGS,
    )

    metrics = evaluate_recall(result, sme_gold(), expected_input_hashes=HASHES)

    assert metrics.valid is False
    assert metrics.recall_by_materiality == {}
    assert "run_status_incomplete" in metrics.gate_reasons


def test_missing_fixture_manifest_identity_invalidates_recall() -> None:
    gold = sme_gold().model_copy(update={"fixture_hashes": {}})

    metrics = evaluate_recall(
        complete_result_with_one_medium_miss(), gold, expected_input_hashes=HASHES
    )

    assert metrics.valid is False
    assert "fixture_manifest_hash_missing" in metrics.gate_reasons
    assert metrics.denominator_by_materiality == {}


def test_missing_evidence_id_rejects_finding_and_records_miss() -> None:
    result = _pipeline_result(
        (_finding("finding-one", "$1", "$2", "missing-old", "missing-new"),)
    )

    metrics = evaluate_recall(result, sme_gold(), expected_input_hashes=HASHES)

    assert metrics.valid is True
    assert metrics.rejected_finding_ids == ("finding-one",)
    assert "healthcare-fsa-limit" in metrics.missed_anchor_ids


def test_required_anchor_page_missing_invalidates_recall() -> None:
    anchor = sme_gold().anchors[0].model_copy(update={"fixture_old_pages": ()})
    gold = sme_gold().model_copy(update={"anchors": (anchor,)})

    metrics = evaluate_recall(
        complete_result_with_one_medium_miss(), gold, expected_input_hashes=HASHES
    )

    assert metrics.valid is False
    assert "anchor_old_page_missing" in metrics.gate_reasons
    assert metrics.recall_by_materiality == {}
