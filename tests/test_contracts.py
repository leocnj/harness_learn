from benefits_compare.contracts import (
    AlignmentStatus,
    ArtifactPaths,
    AssessedFinding,
    AssessmentBatch,
    AssessmentPacket,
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
    InputApproval,
    LlmPreflight,
    Materiality,
    PacketResult,
    PageArtifact,
    PipelineResult,
    ReviewStatus,
    RunStatus,
    SectionAlignment,
    SkippedAssessmentPacket,
    StageRecord,
    TableArtifact,
    TableContext,
    TextBlock,
    VerificationIssue,
    VerificationResult,
)

MODEL_FIELDS = {
    TableContext: ("table_id", "row_index", "column_index", "row_labels", "column_labels"),
    EvidenceRef: (
        "evidence_id",
        "source_filename",
        "source_sha256",
        "pdf_page",
        "printed_page",
        "section_path",
        "excerpt",
        "extraction_method",
        "table_context",
    ),
    TextBlock: ("block_id", "pdf_page", "bbox", "text", "font_size", "font_name"),
    TableArtifact: ("table_id", "pdf_page", "bbox", "rows"),
    PageArtifact: ("pdf_page", "printed_page", "blocks", "tables", "extraction_status", "warnings"),
    DocumentArtifact: (
        "source_path",
        "source_filename",
        "source_sha256",
        "page_count",
        "pages",
        "complete",
        "warnings",
    ),
    BenefitFact: (
        "fact_id",
        "section_id",
        "label",
        "raw_value",
        "normalized_value",
        "value_type",
        "context",
        "qualifiers",
        "evidence_ids",
    ),
    BenefitSection: (
        "section_id",
        "heading",
        "category",
        "parent_heading",
        "page_start",
        "page_end",
        "fact_ids",
        "evidence_ids",
        "entity_names",
    ),
    DocumentInventory: ("document", "sections", "facts", "evidence", "warnings"),
    SectionAlignment: (
        "alignment_id",
        "old_section_id",
        "new_section_id",
        "score",
        "status",
        "signals",
        "absence_search_terms",
    ),
    CandidateFinding: (
        "finding_id",
        "benefit_category",
        "secondary_tags",
        "change_type",
        "old_value",
        "new_value",
        "old_evidence_ids",
        "new_evidence_ids",
        "affected_population",
        "detector_sources",
    ),
    AssessmentPacket: (
        "packet_id",
        "top_level_section",
        "alignment_ids",
        "candidates",
        "evidence",
        "rubric",
        "response_schema",
    ),
    AssessedFinding: (
        "finding_id",
        "benefit_category",
        "secondary_tags",
        "change_type",
        "old_value",
        "new_value",
        "old_evidence_ids",
        "new_evidence_ids",
        "affected_population",
        "detector_sources",
        "materiality",
        "broker_impact",
        "confidence",
        "evidence_status",
        "review_status",
        "model_packet_ids",
        "verification_notes",
    ),
    PacketResult: (
        "packet_id",
        "complete",
        "findings",
        "error_code",
        "warnings",
        "session_id",
        "stats",
    ),
    SkippedAssessmentPacket: (
        "packet_id",
        "top_level_section",
        "serialized_chars",
        "max_serialized_chars",
        "reason",
    ),
    AssessmentBatch: ("packets", "findings", "complete", "skipped_packets"),
    VerificationIssue: ("code", "finding_id", "severity", "message"),
    CoverageLedger: (
        "source_pages",
        "processed_pages",
        "section_ids",
        "aligned_section_ids",
        "candidate_ids",
        "assessed_candidate_ids",
        "packet_ids",
        "failed_packet_ids",
        "skipped_packet_ids",
    ),
    VerificationResult: ("findings", "issues", "coverage", "complete"),
    InputApproval: ("approved", "classification", "input_hashes", "blocking_reasons"),
    LlmPreflight: (
        "complete",
        "executable",
        "version",
        "model",
        "error_code",
        "warnings",
        "details",
    ),
    ComparisonRequest: ("old", "new", "output", "classification", "model"),
    StageRecord: ("name", "status", "warnings", "error_code"),
    PipelineResult: (
        "request",
        "run_status",
        "stage_order",
        "stages",
        "old_inventory",
        "new_inventory",
        "alignments",
        "candidates",
        "assessment",
        "verification",
        "metadata",
    ),
    ArtifactPaths: ("findings", "broker_review", "run", "evidence"),
}


def test_evidence_rejects_nonpositive_pdf_page() -> None:
    try:
        EvidenceRef(
            evidence_id="ev-1",
            source_filename="old.pdf",
            source_sha256="a" * 64,
            pdf_page=0,
            section_path=("Medical",),
            excerpt="$500",
            extraction_method="pdfplumber:text",
            table_context=None,
        )
    except ValueError:
        return
    raise AssertionError("pdf_page=0 must be rejected")


def test_materiality_and_status_values_are_stable() -> None:
    assert Materiality.CRITICAL.value == "critical"
    assert RunStatus.INCOMPLETE.value == "incomplete"


def test_enum_values_match_downstream_contracts() -> None:
    assert tuple(member.value for member in DataClassification) == ("public", "approved-internal")
    assert tuple(member.value for member in Materiality) == ("low", "medium", "high", "critical")
    assert tuple(member.value for member in EvidenceStatus) == (
        "complete",
        "partial",
        "conflicting",
        "missing",
    )
    assert tuple(member.value for member in ReviewStatus) == (
        "provisional_machine_assisted",
        "sme_reviewed",
    )
    assert tuple(member.value for member in RunStatus) == (
        "complete",
        "complete_with_warnings",
        "incomplete",
    )
    assert tuple(member.value for member in ChangeType) == (
        "numeric_changed",
        "text_changed",
        "qualifier_changed",
        "added",
        "removed",
        "entity_changed",
    )
    assert tuple(member.value for member in AlignmentStatus) == (
        "matched",
        "ambiguous",
        "old_only",
        "new_only",
    )
    assert tuple(member.value for member in ExtractionStatus) == (
        "text",
        "partial",
        "empty",
        "image_only",
    )


def test_models_expose_stable_field_map_and_are_frozen() -> None:
    for model, expected_fields in MODEL_FIELDS.items():
        assert tuple(model.model_fields) == expected_fields
        assert model.model_config.get("frozen") is True
        assert model.model_config.get("extra") == "forbid"


def test_candidate_defaults_are_empty_tuples() -> None:
    finding = CandidateFinding(
        finding_id="finding-1",
        benefit_category="medical",
        change_type=ChangeType.ADDED,
        old_value=None,
        new_value="$50",
        old_evidence_ids=(),
        new_evidence_ids=("ev-1",),
        affected_population="employee only",
        detector_sources=("table-diff",),
    )

    assert finding.secondary_tags == ()
