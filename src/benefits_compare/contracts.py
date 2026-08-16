from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

type Sha256Str = str
type BBox = tuple[float, float, float, float]
type StringMap = dict[str, str]
type JsonMap = dict[str, Any]


class FrozenContract(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class StableStrEnum(str, Enum):
    pass


class DataClassification(StableStrEnum):
    PUBLIC = "public"
    APPROVED_INTERNAL = "approved-internal"


class Materiality(StableStrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class EvidenceStatus(StableStrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    CONFLICTING = "conflicting"
    MISSING = "missing"


class ReviewStatus(StableStrEnum):
    PROVISIONAL_MACHINE_ASSISTED = "provisional_machine_assisted"
    SME_REVIEWED = "sme_reviewed"


class RunStatus(StableStrEnum):
    COMPLETE = "complete"
    COMPLETE_WITH_WARNINGS = "complete_with_warnings"
    INCOMPLETE = "incomplete"


class ChangeType(StableStrEnum):
    NUMERIC_CHANGED = "numeric_changed"
    TEXT_CHANGED = "text_changed"
    QUALIFIER_CHANGED = "qualifier_changed"
    ADDED = "added"
    REMOVED = "removed"
    ENTITY_CHANGED = "entity_changed"


class AlignmentStatus(StableStrEnum):
    MATCHED = "matched"
    AMBIGUOUS = "ambiguous"
    OLD_ONLY = "old_only"
    NEW_ONLY = "new_only"


class ExtractionStatus(StableStrEnum):
    TEXT = "text"
    PARTIAL = "partial"
    EMPTY = "empty"
    IMAGE_ONLY = "image_only"


class TableContext(FrozenContract):
    table_id: str = Field(min_length=1)
    row_index: int = Field(ge=0)
    column_index: int = Field(ge=0)
    row_labels: tuple[str, ...]
    column_labels: tuple[str, ...]


class EvidenceRef(FrozenContract):
    evidence_id: str = Field(min_length=1)
    source_filename: str = Field(min_length=1)
    source_sha256: Sha256Str = Field(pattern=r"^[0-9a-f]{64}$")
    pdf_page: int = Field(ge=1)
    printed_page: str | None = None
    section_path: tuple[str, ...]
    excerpt: str = Field(min_length=1, max_length=1200)
    extraction_method: str = Field(min_length=1)
    table_context: TableContext | None = None


class TextBlock(FrozenContract):
    block_id: str = Field(min_length=1)
    pdf_page: int = Field(ge=1)
    bbox: BBox
    text: str = Field(min_length=1)
    font_size: float | None
    font_name: str | None


class TableArtifact(FrozenContract):
    table_id: str = Field(min_length=1)
    pdf_page: int = Field(ge=1)
    bbox: BBox | None
    rows: tuple[tuple[str, ...], ...]


class PageArtifact(FrozenContract):
    pdf_page: int = Field(ge=1)
    printed_page: str | None
    blocks: tuple[TextBlock, ...]
    tables: tuple[TableArtifact, ...]
    extraction_status: ExtractionStatus
    warnings: tuple[str, ...] = ()


class DocumentArtifact(FrozenContract):
    source_path: str = Field(min_length=1)
    source_filename: str = Field(min_length=1)
    source_sha256: Sha256Str = Field(pattern=r"^[0-9a-f]{64}$")
    page_count: int = Field(ge=1)
    pages: tuple[PageArtifact, ...]
    complete: bool
    warnings: tuple[str, ...] = ()

    @model_validator(mode="after")
    def validate_page_count(self) -> DocumentArtifact:
        if len(self.pages) != self.page_count:
            raise ValueError("page_count must match the number of page artifacts")
        return self


class BenefitFact(FrozenContract):
    fact_id: str = Field(min_length=1)
    section_id: str = Field(min_length=1)
    label: str = Field(min_length=1)
    raw_value: str | None
    normalized_value: str | None
    value_type: str = Field(min_length=1)
    context: str = Field(min_length=1)
    qualifiers: tuple[str, ...] = ()
    evidence_ids: tuple[str, ...]


class BenefitSection(FrozenContract):
    section_id: str = Field(min_length=1)
    heading: str = Field(min_length=1)
    category: str = Field(min_length=1)
    parent_heading: str | None
    page_start: int = Field(ge=1)
    page_end: int = Field(ge=1)
    fact_ids: tuple[str, ...]
    evidence_ids: tuple[str, ...]
    entity_names: tuple[str, ...] = ()

    @model_validator(mode="after")
    def validate_page_range(self) -> BenefitSection:
        if self.page_end < self.page_start:
            raise ValueError("page_end must be greater than or equal to page_start")
        return self


class DocumentInventory(FrozenContract):
    document: DocumentArtifact
    sections: tuple[BenefitSection, ...]
    facts: tuple[BenefitFact, ...]
    evidence: tuple[EvidenceRef, ...]
    warnings: tuple[str, ...] = ()


class SectionAlignment(FrozenContract):
    alignment_id: str = Field(min_length=1)
    old_section_id: str | None
    new_section_id: str | None
    score: float = Field(ge=0, le=1)
    status: AlignmentStatus
    signals: tuple[str, ...] = ()
    absence_search_terms: tuple[str, ...] = ()

    @model_validator(mode="after")
    def validate_disposition(self) -> SectionAlignment:
        if self.old_section_id is None and self.new_section_id is None:
            raise ValueError("at least one section identifier is required")
        if self.status in {AlignmentStatus.MATCHED, AlignmentStatus.AMBIGUOUS} and (
            self.old_section_id is None or self.new_section_id is None
        ):
            raise ValueError("matched and ambiguous alignments require both section identifiers")
        if self.status is AlignmentStatus.OLD_ONLY and self.new_section_id is not None:
            raise ValueError("old_only alignments cannot carry a new section identifier")
        if self.status is AlignmentStatus.NEW_ONLY and self.old_section_id is not None:
            raise ValueError("new_only alignments cannot carry an old section identifier")
        return self


class CandidateFinding(FrozenContract):
    finding_id: str = Field(min_length=1)
    benefit_category: str = Field(min_length=1)
    secondary_tags: tuple[str, ...] = ()
    change_type: ChangeType
    old_value: str | None
    new_value: str | None
    old_evidence_ids: tuple[str, ...]
    new_evidence_ids: tuple[str, ...]
    affected_population: str = Field(min_length=1)
    detector_sources: tuple[str, ...]


class AssessmentPacket(FrozenContract):
    packet_id: str = Field(min_length=1)
    top_level_section: str = Field(min_length=1)
    alignment_ids: tuple[str, ...]
    candidates: tuple[CandidateFinding, ...]
    evidence: tuple[EvidenceRef, ...]
    rubric: str = Field(min_length=1)
    response_schema: JsonMap


class AssessedFinding(CandidateFinding):
    materiality: Materiality
    broker_impact: str = Field(min_length=1)
    confidence: float = Field(ge=0, le=1)
    evidence_status: EvidenceStatus
    review_status: ReviewStatus
    model_packet_ids: tuple[str, ...] = ()
    verification_notes: tuple[str, ...] = ()


class PacketResult(FrozenContract):
    packet_id: str = Field(min_length=1)
    complete: bool
    findings: tuple[AssessedFinding, ...]
    error_code: str | None
    warnings: tuple[str, ...] = ()
    session_id: str | None
    stats: JsonMap = Field(default_factory=dict)


class SkippedAssessmentPacket(FrozenContract):
    packet_id: str = Field(min_length=1)
    top_level_section: str = Field(min_length=1)
    serialized_chars: int = Field(ge=1)
    max_serialized_chars: int = Field(ge=1)
    reason: str = Field(min_length=1)


class AssessmentBatch(FrozenContract):
    packets: tuple[PacketResult, ...]
    findings: tuple[AssessedFinding, ...]
    complete: bool
    skipped_packets: tuple[SkippedAssessmentPacket, ...] = ()


class VerificationIssue(FrozenContract):
    code: str = Field(min_length=1)
    finding_id: str | None
    severity: Materiality
    message: str = Field(min_length=1)


class CoverageLedger(FrozenContract):
    source_pages: tuple[int, ...]
    processed_pages: tuple[int, ...]
    section_ids: tuple[str, ...]
    aligned_section_ids: tuple[str, ...]
    candidate_ids: tuple[str, ...]
    assessed_candidate_ids: tuple[str, ...]
    packet_ids: tuple[str, ...]
    failed_packet_ids: tuple[str, ...] = ()
    skipped_packet_ids: tuple[str, ...] = ()


class VerificationResult(FrozenContract):
    findings: tuple[AssessedFinding, ...]
    issues: tuple[VerificationIssue, ...]
    coverage: CoverageLedger
    complete: bool


class InputApproval(FrozenContract):
    approved: bool
    classification: DataClassification
    input_hashes: StringMap
    blocking_reasons: tuple[str, ...] = ()


class LlmPreflight(FrozenContract):
    complete: bool
    executable: str
    version: str | None
    model: str | None
    error_code: str | None
    warnings: tuple[str, ...] = ()
    details: JsonMap = Field(default_factory=dict)


class ComparisonRequest(FrozenContract):
    old: str = Field(min_length=1)
    new: str = Field(min_length=1)
    output: str = Field(min_length=1)
    classification: DataClassification
    model: str = Field(min_length=1)


class StageRecord(FrozenContract):
    name: str = Field(min_length=1)
    status: RunStatus
    warnings: tuple[str, ...] = ()
    error_code: str | None


class PipelineResult(FrozenContract):
    request: ComparisonRequest
    run_status: RunStatus
    stage_order: tuple[str, ...]
    stages: tuple[StageRecord, ...]
    old_inventory: DocumentInventory | None
    new_inventory: DocumentInventory | None
    alignments: tuple[SectionAlignment, ...]
    candidates: tuple[CandidateFinding, ...]
    assessment: AssessmentBatch | None
    verification: VerificationResult | None
    metadata: JsonMap = Field(default_factory=dict)


class ArtifactPaths(FrozenContract):
    findings: str = Field(min_length=1)
    broker_review: str = Field(min_length=1)
    run: str = Field(min_length=1)
    evidence: str = Field(min_length=1)
