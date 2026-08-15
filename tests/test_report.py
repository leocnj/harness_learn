from __future__ import annotations

import json
from pathlib import Path

from benefits_compare.contracts import (
    AlignmentStatus,
    ArtifactPaths,
    AssessedFinding,
    AssessmentBatch,
    BenefitFact,
    BenefitSection,
    CandidateFinding,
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
    StageRecord,
    TableArtifact,
    TableContext,
    VerificationIssue,
    VerificationResult,
)
from benefits_compare.report import write_artifacts

OLD_SHA = "a" * 64
NEW_SHA = "b" * 64


def test_report_writes_required_artifacts(tmp_path: Path) -> None:
    paths = write_artifacts(complete_result(), tmp_path)

    assert isinstance(paths, ArtifactPaths)
    assert Path(paths.findings).name == "findings.json"
    assert Path(paths.broker_review).name == "broker-review.md"
    assert Path(paths.run).name == "run.json"
    assert Path(paths.evidence).is_dir()
    assert json.loads(Path(paths.findings).read_text())
    assert json.loads(Path(paths.run).read_text())


def test_incomplete_report_cannot_say_no_material_changes(tmp_path: Path) -> None:
    text = Path(write_artifacts(incomplete_empty_result(), tmp_path).broker_review).read_text()

    assert "INCOMPLETE" in text
    assert "No material changes found" not in text


def test_report_does_not_claim_no_changes_without_verification(tmp_path: Path) -> None:
    result = complete_result().model_copy(update={"verification": None})
    text = Path(write_artifacts(result, tmp_path).broker_review).read_text()

    assert "No material changes found" not in text


def test_markdown_is_deterministic_ordered_and_carries_required_notices(tmp_path: Path) -> None:
    result = material_result()
    first = Path(write_artifacts(result, tmp_path / "first").broker_review).read_text()
    second = Path(write_artifacts(result, tmp_path / "second").broker_review).read_text()

    assert first == second
    assert first.startswith("# Run status: COMPLETE")
    assert first.index("## Coverage") < first.index("> Internal broker review only.")
    assert first.index("### Critical finding") < first.index("### High finding")
    assert first.index("### High finding") < first.index("### Medium finding")
    assert first.index("### Medium finding") < first.index("### Low finding")
    assert "> Internal broker review only. Confirm every finding before external reuse." in first
    assert "> Benefits booklets are summaries; governing plan documents control where they differ." in first
    assert "Old value:" in first
    assert "New value:" in first
    assert "Affected population:" in first
    assert "Potential impact:" in first
    assert "Evidence pages:" in first
    assert "Confidence:" in first
    assert "Evidence status:" in first
    assert "[ ] Confirm" in first
    assert "[ ] Reject" in first
    assert "[ ] Escalate" in first


def test_nonmaterial_candidates_stay_in_json_and_markdown_escapes_excerpts(
    tmp_path: Path,
) -> None:
    result = material_result()
    paths = write_artifacts(result, tmp_path)
    findings_text = Path(paths.findings).read_text()
    findings_payload = json.loads(findings_text)
    markdown = Path(paths.broker_review).read_text()

    assert "nonmaterial-only" in findings_text
    nonmaterial = next(
        record for record in findings_payload["findings"] if record["finding_id"] == "nonmaterial-only"
    )
    assert nonmaterial["materiality"] is None
    assert nonmaterial["evidence_status"] is None
    assert "nonmaterial-only" not in markdown
    assert "\n# injected heading" not in markdown
    assert "injected heading" in markdown


def test_run_json_contains_safe_audit_metadata_without_credentials(tmp_path: Path) -> None:
    result = material_result()
    paths = write_artifacts(result, tmp_path)
    text = Path(paths.run).read_text()
    payload = json.loads(text)

    assert payload["classification"] == "approved-internal"
    assert payload["input_hashes"] == {"old": OLD_SHA, "new": NEW_SHA}
    assert payload["versions"]["report"] == "task-10-test"
    assert payload["settings"]["gemini_model"] == "gemini-3.5-flash"
    assert payload["model_stats"]["packets"][0]["stats"]["requests"] == 1
    assert "gemini_api_key" not in text
    assert "secret-token" not in text
    assert "raw model response" not in text


def test_evidence_artifacts_cover_pages_tables_alignments_and_absence_searches(
    tmp_path: Path,
) -> None:
    paths = write_artifacts(complete_result(), tmp_path)
    evidence_dir = Path(paths.evidence)

    assert {
        "pages.json",
        "tables.json",
        "alignments.json",
        "absence-searches.json",
        "evidence.json",
    }.issubset({path.name for path in evidence_dir.iterdir()})
    pages = json.loads((evidence_dir / "pages.json").read_text())
    tables = json.loads((evidence_dir / "tables.json").read_text())
    alignments = json.loads((evidence_dir / "alignments.json").read_text())
    absence_searches = json.loads((evidence_dir / "absence-searches.json").read_text())

    assert pages["old"]["pages"][0]["pdf_page"] == 1
    assert tables["new"][0]["table_id"] == "medical-table"
    assert alignments[0]["alignment_id"] == "alignment-medical"
    assert absence_searches[0]["search_terms"] == ["medical", "premium"]


def test_output_paths_are_contained_and_no_temporary_files_remain(tmp_path: Path) -> None:
    output_dir = tmp_path / "nested" / "artifacts"
    paths = write_artifacts(complete_result(), output_dir)
    root = output_dir.resolve()

    for path in (
        Path(paths.findings),
        Path(paths.broker_review),
        Path(paths.run),
        Path(paths.evidence),
    ):
        assert path.resolve().is_relative_to(root)
    assert not list(root.rglob("*.tmp"))


def complete_result() -> PipelineResult:
    return material_result().model_copy(
        update={
            "candidates": (),
            "verification": VerificationResult(
                findings=(),
                issues=(),
                coverage=coverage(),
                complete=True,
            ),
        }
    )


def incomplete_empty_result() -> PipelineResult:
    result = complete_result()
    return result.model_copy(
        update={
            "run_status": RunStatus.INCOMPLETE,
            "verification": result.verification.model_copy(update={"complete": False}),
        }
    )


def material_result() -> PipelineResult:
    evidence_old = make_evidence("old-premium", OLD_SHA, "old.pdf", "$500")
    evidence_new = make_evidence("new-premium", NEW_SHA, "new.pdf", "# injected heading\n$600")
    old = make_inventory("old.pdf", OLD_SHA, evidence_old, "old-premium")
    new = make_inventory("new.pdf", NEW_SHA, evidence_new, "new-premium")
    candidates = (
        candidate("critical", "$1", "$2"),
        candidate("high", "$3", "$4"),
        candidate("medium", "$5", "$6"),
        candidate("low", "$7", "$8"),
        candidate("nonmaterial-only", "same", "same"),
    )
    findings = (
        finding("critical", Materiality.CRITICAL, EvidenceStatus.COMPLETE, 0.9),
        finding("high", Materiality.HIGH, EvidenceStatus.PARTIAL, 0.8),
        finding("medium", Materiality.MEDIUM, EvidenceStatus.CONFLICTING, 0.2),
        finding("low", Materiality.LOW, EvidenceStatus.COMPLETE, 0.1),
    )
    assessment = AssessmentBatch(
        packets=(
            PacketResult(
                packet_id="packet-medical",
                complete=True,
                findings=findings,
                error_code=None,
                warnings=(),
                session_id="session-1",
                stats={
                    "requests": 1,
                    "raw_response": "raw model response",
                    "secret": "secret-token",
                },
            ),
        ),
        findings=findings,
        complete=True,
    )
    verification = VerificationResult(
        findings=findings,
        issues=(
            VerificationIssue(
                code="low_warning",
                finding_id="low",
                severity=Materiality.LOW,
                message="minor review warning",
            ),
        ),
        coverage=coverage(),
        complete=True,
    )
    return PipelineResult(
        request=ComparisonRequest(
            old="/inputs/old.pdf",
            new="/inputs/new.pdf",
            output="/outputs/run",
            classification=DataClassification.APPROVED_INTERNAL,
            model="gemini-3.5-flash",
        ),
        run_status=RunStatus.COMPLETE,
        stage_order=("ingest", "inventory", "align", "diff", "assess", "verify"),
        stages=(
            StageRecord(name="verify", status=RunStatus.COMPLETE, warnings=(), error_code=None),
        ),
        old_inventory=old,
        new_inventory=new,
        alignments=(
            SectionAlignment(
                alignment_id="alignment-medical",
                old_section_id="old-medical",
                new_section_id="new-medical",
                score=0.99,
                status=AlignmentStatus.MATCHED,
                signals=("heading",),
                absence_search_terms=("medical", "premium"),
            ),
        ),
        candidates=candidates,
        assessment=assessment,
        verification=verification,
        metadata={
            "versions": {"report": "task-10-test"},
            "settings": {"gemini_model": "gemini-3.5-flash", "gemini_api_key": "secret-token"},
            "credentials": {"access_token": "secret-token"},
        },
    )


def candidate(finding_id: str, old_value: str, new_value: str) -> CandidateFinding:
    return CandidateFinding(
        finding_id=finding_id,
        benefit_category="coverage",
        secondary_tags=("premium",),
        change_type=ChangeType.TEXT_CHANGED,
        old_value=old_value,
        new_value=new_value,
        old_evidence_ids=("old-premium",),
        new_evidence_ids=("new-premium",),
        affected_population="employee only",
        detector_sources=("fact-diff",),
    )


def finding(
    finding_id: str,
    materiality: Materiality,
    evidence_status: EvidenceStatus,
    confidence: float,
) -> AssessedFinding:
    return AssessedFinding(
        **candidate(finding_id, "old", "new").model_dump(),
        materiality=materiality,
        broker_impact="Review [this] impact.\n# injected heading",
        confidence=confidence,
        evidence_status=evidence_status,
        review_status=ReviewStatus.PROVISIONAL_MACHINE_ASSISTED,
        model_packet_ids=("packet-medical",),
        verification_notes=(),
    )


def coverage() -> CoverageLedger:
    return CoverageLedger(
        source_pages=(1, 2),
        processed_pages=(1, 2),
        section_ids=("new-medical", "old-medical"),
        aligned_section_ids=("new-medical", "old-medical"),
        candidate_ids=("critical", "high", "medium", "low", "nonmaterial-only"),
        assessed_candidate_ids=("critical", "high", "medium", "low"),
        packet_ids=("packet-medical",),
        failed_packet_ids=(),
    )


def make_inventory(
    filename: str,
    source_sha: str,
    evidence_ref: EvidenceRef,
    evidence_id: str,
) -> DocumentInventory:
    section_id = "old-medical" if filename == "old.pdf" else "new-medical"
    section = BenefitSection(
        section_id=section_id,
        heading="Medical Benefits",
        category="coverage",
        parent_heading=None,
        page_start=1,
        page_end=1,
        fact_ids=(f"{section_id}:fact",),
        evidence_ids=(evidence_id,),
    )
    fact = BenefitFact(
        fact_id=f"{section_id}:fact",
        section_id=section_id,
        label="Premium",
        raw_value=evidence_ref.excerpt,
        normalized_value=evidence_ref.excerpt,
        value_type="text",
        context="population=employee only",
        evidence_ids=(evidence_id,),
    )
    page = PageArtifact(
        pdf_page=1,
        printed_page="1",
        blocks=(),
        tables=(
            TableArtifact(
                table_id="medical-table",
                pdf_page=1,
                bbox=None,
                rows=(("Plan", "Premium"), ("PPO", evidence_ref.excerpt)),
            ),
        ),
        extraction_status=ExtractionStatus.TEXT,
    )
    document = DocumentArtifact(
        source_path=f"/inputs/{filename}",
        source_filename=filename,
        source_sha256=source_sha,
        page_count=1,
        pages=(page,),
        complete=True,
    )
    return DocumentInventory(
        document=document,
        sections=(section,),
        facts=(fact,),
        evidence=(evidence_ref,),
    )


def make_evidence(evidence_id: str, source_sha: str, filename: str, excerpt: str) -> EvidenceRef:
    return EvidenceRef(
        evidence_id=evidence_id,
        source_filename=filename,
        source_sha256=source_sha,
        pdf_page=1,
        printed_page="1",
        section_path=("Medical Benefits",),
        excerpt=excerpt,
        extraction_method="text-block",
        table_context=TableContext(
            table_id="medical-table",
            row_index=1,
            column_index=1,
            row_labels=("PPO",),
            column_labels=("Premium",),
        ),
    )
