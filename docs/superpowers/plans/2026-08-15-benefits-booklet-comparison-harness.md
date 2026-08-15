# Benefits Booklet Comparison Harness Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a recall-first local CLI and Codex skill that compare two benefits booklets, use Gemini CLI with the user's Google AI Pro subscription for bounded semantic review, and produce broker-verifiable findings with page-level evidence.

**Architecture:** A Python pipeline extracts page-aware evidence locally, inventories and aligns benefits provisions, computes deterministic deltas, sends bounded JSON packets to an isolated `gemini` subprocess, verifies every returned claim, and writes audit JSON plus an internal Markdown review. Failure coverage is explicit: any required extraction, alignment, Gemini, or verification gap makes the run incomplete.

**Tech Stack:** Python 3.12-3.14, `uv`, Pydantic 2, pdfplumber, pypdf, RapidFuzz, pytest, Ruff, Poppler, Gemini CLI 0.46.0 or newer, Gemini model `gemini-3.5-flash`.

## Global Constraints

- Compare exactly two explicit local PDFs: `--old`, `--new`, and `--output` are required.
- Require `--data-classification public|approved-internal`; reject prohibited or detected PII/PHI-bearing inputs.
- Use the official Gemini CLI through its documented executable only; never read or reuse OAuth tokens.
- Pin each model call to `gemini-3.5-flash`; do not use Auto routing, Pro fallback, API keys, Vertex AI, or paid overage.
- Send only bounded aligned-section packets to Google; extraction, diffing, verification, and reporting remain local.
- Invoke Gemini without a shell, disable extensions, deny all tools, use an isolated temporary working directory, and delete each packet session.
- Preserve source filename, SHA-256, PDF page, printed page when known, section path, bounded excerpt, and full table coordinates.
- Retain plausible Low through Critical findings; keep Non-material candidates in JSON only.
- A required-stage failure produces `incomplete`; only a fully complete run may state that no material changes were found.
- Require broker confirmation before findings are reused externally.
- Do not add OCR, multi-document reconciliation, batch mode, client-ready reports, or provider adapters in version 1.
- Keep the source PDFs unchanged and out of commits unless the repository owner explicitly approves adding them.

---

## Planned File Map

```text
pyproject.toml                         Packaging, dependencies, CLI entry point, pytest and Ruff settings
uv.lock                               Reproducible dependency resolution
src/benefits_compare/__init__.py      Package version
src/benefits_compare/contracts.py     Stable Pydantic contracts and enums shared by all stages
src/benefits_compare/settings.py      Runtime settings and subscription-only invariants
src/benefits_compare/privacy.py       Classification and high-risk PII/PHI preflight
src/benefits_compare/ingest.py        PDF validation and page/block/table extraction
src/benefits_compare/inventory.py     Benefits sections, facts, qualifiers, and printed-page detection
src/benefits_compare/align.py         Section and provision alignment
src/benefits_compare/diff.py          Deterministic change candidates
src/benefits_compare/rubric.py        Broker categories and baseline materiality rules
src/benefits_compare/gemini_cli.py    Constrained Gemini CLI subprocess and session cleanup
src/benefits_compare/assess.py        Packet construction, model schema repair, and deduplication
src/benefits_compare/verify.py        Evidence support and completeness verification
src/benefits_compare/report.py        JSON, Markdown, and evidence artifact writers
src/benefits_compare/pipeline.py      Stage orchestration and terminal run status
src/benefits_compare/cli.py           Argument parsing, exit codes, and user-facing diagnostics
src/benefits_compare/resources/assess.md             Assessment prompt
src/benefits_compare/resources/repair.md             Schema-repair prompt
src/benefits_compare/resources/gemini-deny-tools.toml Gemini deny-all policy
skills/benefits-booklet-compare/SKILL.md              Thin Codex operating skill
benchmarks/old-national-2025-2026/gold.json           Provisional broker-style gold set
benchmarks/old-national-2025-2026/README.md            Benchmark provenance and SME review process
tests/fixtures/                    Small generated PDFs and captured Gemini JSON envelopes
tests/test_*.py                    Focused unit and integration tests by component
README.md                          Installation, authentication, usage, privacy, and result semantics
```

## Stable Interfaces

These signatures are shared across tasks and must not drift:

| Function | Arguments | Return type |
|---|---|---|
| `inspect_inputs` | `old: Path, new: Path, classification: DataClassification` | `InputApproval` |
| `extract_pdf` | `path: Path` | `DocumentArtifact` |
| `build_inventory` | `document: DocumentArtifact` | `DocumentInventory` |
| `align_inventories` | `old: DocumentInventory, new: DocumentInventory` | `list[SectionAlignment]` |
| `detect_changes` | `old: DocumentInventory, new: DocumentInventory, alignments: list[SectionAlignment]` | `list[CandidateFinding]` |
| `build_packets` | `old: DocumentInventory, new: DocumentInventory, alignments: list[SectionAlignment], candidates: list[CandidateFinding]` | `list[AssessmentPacket]` |
| `assess_packets` | `packets: list[AssessmentPacket], runner: GeminiCliRunner` | `AssessmentBatch` |
| `verify_findings` | `old: DocumentInventory, new: DocumentInventory, batch: AssessmentBatch` | `VerificationResult` |
| `write_artifacts` | `result: PipelineResult, output_dir: Path` | `ArtifactPaths` |
| `run_comparison` | `request: ComparisonRequest, runner: GeminiCliRunner` | `PipelineResult` |

---

### Task 1: Package Skeleton and Domain Contracts

**Files:**
- Create: `pyproject.toml`
- Create: `src/benefits_compare/__init__.py`
- Create: `src/benefits_compare/contracts.py`
- Create: `tests/test_contracts.py`

**Interfaces:**
- Consumes: None.
- Produces: all enums and Pydantic models named in the stable interfaces.

- [ ] **Step 1: Create package metadata and test configuration**

```toml
[project]
name = "benefits-booklet-compare"
version = "0.1.0"
requires-python = ">=3.12,<3.15"
dependencies = [
  "packaging>=25,<26",
  "pdfplumber>=0.11,<0.12",
  "pydantic>=2.11,<3",
  "pypdf>=6,<7",
  "rapidfuzz>=3.13,<4",
]

[project.scripts]
benefits-compare = "benefits_compare.cli:main"

[dependency-groups]
dev = ["pytest>=8.4,<9", "pytest-cov>=6,<7", "reportlab>=4.4,<5", "ruff>=0.12,<1"]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-ra --strict-markers"

[tool.ruff]
line-length = 100
target-version = "py312"
```

- [ ] **Step 2: Write the failing contract tests**

```python
from benefits_compare.contracts import EvidenceRef, Materiality, RunStatus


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
```

- [ ] **Step 3: Run the tests to verify the missing package failure**

Run: `uv run pytest tests/test_contracts.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'benefits_compare'`.

- [ ] **Step 4: Implement the contract module**

Define string enums `DataClassification`, `Materiality`, `EvidenceStatus`, `ReviewStatus`, `RunStatus`, `ChangeType`, `AlignmentStatus`, and `ExtractionStatus`. Define immutable Pydantic models for `TableContext`, `EvidenceRef`, `TextBlock`, `TableArtifact`, `PageArtifact`, `DocumentArtifact`, `BenefitFact`, `BenefitSection`, `DocumentInventory`, `SectionAlignment`, `CandidateFinding`, `AssessmentPacket`, `AssessedFinding`, `PacketResult`, `AssessmentBatch`, `VerificationIssue`, `CoverageLedger`, `VerificationResult`, `InputApproval`, `GeminiPreflight`, `ComparisonRequest`, `StageRecord`, `PipelineResult`, and `ArtifactPaths`.

Use strict field constraints, including:

```python
class EvidenceRef(BaseModel):
    model_config = ConfigDict(frozen=True)
    evidence_id: str
    source_filename: str
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    pdf_page: int = Field(ge=1)
    printed_page: str | None = None
    section_path: tuple[str, ...]
    excerpt: str = Field(min_length=1, max_length=1200)
    extraction_method: str
    table_context: TableContext | None = None


class CandidateFinding(BaseModel):
    finding_id: str
    benefit_category: str
    secondary_tags: tuple[str, ...] = ()
    change_type: ChangeType
    old_value: str | None
    new_value: str | None
    old_evidence_ids: tuple[str, ...]
    new_evidence_ids: tuple[str, ...]
    affected_population: str
    detector_sources: tuple[str, ...]
```

Use this exact field map for the remaining cross-task models:

| Model | Required fields |
|---|---|
| `TableContext` | `table_id`, `row_index`, `column_index`, `row_labels`, `column_labels` |
| `TextBlock` | `block_id`, `pdf_page`, `bbox`, `text`, `font_size`, `font_name` |
| `TableArtifact` | `table_id`, `pdf_page`, `bbox`, `rows` |
| `PageArtifact` | `pdf_page`, `printed_page`, `blocks`, `tables`, `extraction_status`, `warnings` |
| `DocumentArtifact` | `source_path`, `source_filename`, `source_sha256`, `page_count`, `pages`, `complete`, `warnings` |
| `BenefitFact` | `fact_id`, `section_id`, `label`, `raw_value`, `normalized_value`, `value_type`, `context`, `qualifiers`, `evidence_ids` |
| `BenefitSection` | `section_id`, `heading`, `category`, `parent_heading`, `page_start`, `page_end`, `fact_ids`, `evidence_ids`, `entity_names` |
| `DocumentInventory` | `document`, `sections`, `facts`, `evidence`, `warnings` |
| `SectionAlignment` | `alignment_id`, `old_section_id`, `new_section_id`, `score`, `status`, `signals`, `absence_search_terms` |
| `AssessmentPacket` | `packet_id`, `top_level_section`, `alignment_ids`, `candidates`, `evidence`, `rubric`, `response_schema` |
| `AssessedFinding` | all `CandidateFinding` fields plus `materiality`, `broker_impact`, `confidence`, `evidence_status`, `review_status`, `model_packet_ids`, `verification_notes` |
| `PacketResult` | `packet_id`, `complete`, `findings`, `error_code`, `warnings`, `session_id`, `stats` |
| `AssessmentBatch` | `packets`, `findings`, `complete` |
| `VerificationIssue` | `code`, `finding_id`, `severity`, `message` |
| `CoverageLedger` | `source_pages`, `processed_pages`, `section_ids`, `aligned_section_ids`, `candidate_ids`, `assessed_candidate_ids`, `packet_ids`, `failed_packet_ids` |
| `VerificationResult` | `findings`, `issues`, `coverage`, `complete` |
| `InputApproval` | `approved`, `classification`, `input_hashes`, `blocking_reasons` |
| `GeminiPreflight` | `complete`, `executable`, `version`, `model`, `error_code`, `warnings` |
| `ComparisonRequest` | `old`, `new`, `output`, `classification`, `model` |
| `StageRecord` | `name`, `status`, `warnings`, `error_code` |
| `PipelineResult` | `request`, `run_status`, `stage_order`, `stages`, `old_inventory`, `new_inventory`, `alignments`, `candidates`, `assessment`, `verification`, `metadata` |
| `ArtifactPaths` | `findings`, `broker_review`, `run`, `evidence` |

- [ ] **Step 5: Lock dependencies and run contract tests**

Run: `uv lock && uv run pytest tests/test_contracts.py -v`
Expected: PASS.

- [ ] **Step 6: Commit the contract foundation**

```bash
git add pyproject.toml uv.lock src/benefits_compare/__init__.py src/benefits_compare/contracts.py tests/test_contracts.py
git commit -m "feat: define comparison domain contracts"
```

---

### Task 2: Runtime Settings and Document Classification Gate

**Files:**
- Create: `src/benefits_compare/settings.py`
- Create: `src/benefits_compare/privacy.py`
- Create: `tests/test_settings.py`
- Create: `tests/test_privacy.py`

**Interfaces:**
- Consumes: `DataClassification`, `InputApproval`.
- Produces: `HarnessSettings.from_env()`, `inspect_inputs(...)`.

- [ ] **Step 1: Write failing settings tests**

```python
def test_settings_pin_subscription_flash(monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    settings = HarnessSettings.from_env({})
    assert settings.gemini_model == "gemini-3.5-flash"
    assert settings.allow_paid_overage is False


def test_api_credentials_are_rejected(monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "present-but-never-read")
    with pytest.raises(ConfigurationError, match="GEMINI_API_KEY"):
        HarnessSettings.from_env()
```

- [ ] **Step 2: Run the settings tests and confirm failure**

Run: `uv run pytest tests/test_settings.py -v`
Expected: FAIL because `settings.py` does not exist.

- [ ] **Step 3: Implement immutable subscription-only settings**

```python
@dataclass(frozen=True)
class HarnessSettings:
    gemini_executable: str = "gemini"
    gemini_model: str = "gemini-3.5-flash"
    minimum_gemini_version: Version = Version("0.46.0")
    allow_paid_overage: bool = False
    packet_timeout_seconds: int = 180
    max_packet_attempts: int = 2
    alignment_threshold: float = 0.72
    ambiguity_margin: float = 0.08

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "HarnessSettings":
        values = os.environ if env is None else env
        blocked = tuple(name for name in PROHIBITED_AUTH_VARS if values.get(name))
        if blocked:
            raise ConfigurationError(
                f"Prohibited Gemini authentication variables: {', '.join(blocked)}"
            )
        return cls(
            gemini_executable=values.get("BENEFITS_COMPARE_GEMINI_BIN", "gemini"),
            gemini_model=values.get("BENEFITS_COMPARE_MODEL", "gemini-3.5-flash"),
            packet_timeout_seconds=int(values.get("BENEFITS_COMPARE_TIMEOUT", "180")),
            max_packet_attempts=int(values.get("BENEFITS_COMPARE_ATTEMPTS", "2")),
        )
```

Reject nonempty `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `GOOGLE_APPLICATION_CREDENTIALS`, `GOOGLE_CLOUD_PROJECT`, and `GOOGLE_CLOUD_PROJECT_ID`. Accept only `BENEFITS_COMPARE_GEMINI_BIN`, `BENEFITS_COMPARE_MODEL`, and bounded timeout/retry overrides.

- [ ] **Step 4: Write failing classification and high-risk-data tests**

```python
def test_explicit_public_pair_is_approved(tmp_path: Path) -> None:
    old, new = write_minimal_pdfs(tmp_path)
    result = inspect_inputs(old, new, DataClassification.PUBLIC)
    assert result.approved is True
    assert result.input_hashes.keys() == {"old", "new"}


@pytest.mark.parametrize(
    "text",
    [
        "SSN 123-45-6789",
        "Patient: Jane Example Date of Birth: 01/02/1980",
        "Member ID: ABC123456 Claim diagnosis: diabetes",
    ],
)
def test_high_risk_member_data_is_rejected(tmp_path: Path, text: str) -> None:
    old, new = write_text_pdfs(tmp_path, text, "public plan summary")
    result = inspect_inputs(old, new, DataClassification.APPROVED_INTERNAL)
    assert result.approved is False
    assert result.blocking_reasons
```

- [ ] **Step 5: Implement input validation and defense-in-depth scanning**

Validate `.pdf` suffix, readability, `%PDF-` signature, distinct resolved paths, and distinct SHA-256 hashes. Scan the first local extraction pass for labeled SSNs, patient plus date-of-birth combinations, and member/claim identifier combinations. Return reasons; do not log matched values.

```python
def inspect_inputs(old: Path, new: Path, classification: DataClassification) -> InputApproval:
    paths = {"old": old.resolve(strict=True), "new": new.resolve(strict=True)}
    hashes = {side: sha256_file(path) for side, path in paths.items()}
    reasons = validate_pdf_pair(paths, hashes) + scan_high_risk_content(paths)
    return InputApproval(
        approved=not reasons,
        classification=classification,
        input_hashes=hashes,
        blocking_reasons=tuple(reasons),
    )
```

- [ ] **Step 6: Run focused tests**

Run: `uv run pytest tests/test_settings.py tests/test_privacy.py -v`
Expected: PASS without printing sensitive matched text.

- [ ] **Step 7: Commit the preflight boundary**

```bash
git add src/benefits_compare/settings.py src/benefits_compare/privacy.py tests/test_settings.py tests/test_privacy.py
git commit -m "feat: enforce subscription and data classification gates"
```

---

### Task 3: Page-Aware PDF Evidence Extraction

**Files:**
- Create: `src/benefits_compare/ingest.py`
- Create: `tests/test_ingest.py`
- Create: `tests/fixtures/build_pdfs.py`

**Interfaces:**
- Consumes: `DocumentArtifact`, `PageArtifact`, `TextBlock`, `TableArtifact`, `ExtractionStatus`.
- Produces: `extract_pdf(path: Path) -> DocumentArtifact`.

- [ ] **Step 1: Create deterministic PDF fixture builders**

Use reportlab to build a two-page text PDF, a page containing a simple 3x3 table, and an image-only page generated entirely under `tmp_path`. Fixture builders must not copy the supplied booklets.

- [ ] **Step 2: Write failing extraction tests**

```python
def test_extract_pdf_preserves_page_and_table_coordinates(tmp_path: Path) -> None:
    pdf = build_table_pdf(tmp_path)
    doc = extract_pdf(pdf)
    assert doc.page_count == 1
    assert doc.pages[0].pdf_page == 1
    assert doc.pages[0].tables[0].rows[1][1] == "$500"
    assert doc.pages[0].tables[0].bbox is not None


def test_image_only_page_is_incomplete(tmp_path: Path) -> None:
    doc = extract_pdf(build_image_only_pdf(tmp_path))
    assert doc.pages[0].extraction_status is ExtractionStatus.IMAGE_ONLY
    assert doc.complete is False
```

- [ ] **Step 3: Run extraction tests and confirm failure**

Run: `uv run pytest tests/test_ingest.py -v`
Expected: FAIL because `extract_pdf` is undefined.

- [ ] **Step 4: Implement PDF validation, blocks, and tables**

Use pypdf for encryption/page/image-object checks and pdfplumber for words, font sizes, coordinates, and `find_tables()`. Group words into lines using a 3-point vertical tolerance. Generate stable evidence IDs from document hash, PDF page, object kind, and object index.

```python
def extract_pdf(path: Path) -> DocumentArtifact:
    digest = sha256_file(path)
    with pdfplumber.open(path) as pdf:
        pages = tuple(
            _extract_page(page, digest, index + 1) for index, page in enumerate(pdf.pages)
        )
    complete = all(page.extraction_status is not ExtractionStatus.IMAGE_ONLY for page in pages)
    return DocumentArtifact(
        source_path=path,
        source_filename=path.name,
        source_sha256=digest,
        page_count=len(pages),
        pages=pages,
        complete=complete,
    )
```

- [ ] **Step 5: Add extraction-warning cases**

Test encrypted input, corrupt input, an empty non-image page, repeated headers, and a table with a merged heading. Encrypted/corrupt inputs raise `IngestError`; empty pages become `EMPTY`; image-only pages make the artifact incomplete.

- [ ] **Step 6: Run extraction tests and lint**

Run: `uv run pytest tests/test_ingest.py -v && uv run ruff check src/benefits_compare/ingest.py tests/test_ingest.py`
Expected: PASS with no Ruff diagnostics.

- [ ] **Step 7: Commit extraction**

```bash
git add src/benefits_compare/ingest.py tests/test_ingest.py tests/fixtures/build_pdfs.py
git commit -m "feat: extract page-aware PDF evidence"
```

---

### Task 4: Benefits Inventory and Fact Normalization

**Files:**
- Create: `src/benefits_compare/inventory.py`
- Create: `tests/test_inventory.py`

**Interfaces:**
- Consumes: `DocumentArtifact`, `TextBlock`, `TableArtifact`.
- Produces: `build_inventory(...) -> DocumentInventory` containing `BenefitSection`, `BenefitFact`, and indexed `EvidenceRef` values.

- [ ] **Step 1: Write failing heading and printed-page tests**

```python
def test_inventory_detects_section_and_printed_page() -> None:
    doc = artifact_with_blocks("HEALTH BENEFITS", "Medical Benefits", "2026 Guide | 8")
    inventory = build_inventory(doc)
    assert inventory.sections[0].category == "coverage"
    assert inventory.sections[0].heading == "Medical Benefits"
    assert inventory.evidence["ev-text-2"].printed_page == "8"
```

- [ ] **Step 2: Write failing fact-context tests**

```python
def test_table_fact_keeps_plan_tier_network_and_population() -> None:
    inventory = build_inventory(medical_summary_artifact())
    fact = next(f for f in inventory.facts if f.normalized_value == "2250 USD")
    assert fact.context == {
        "plan": "HDHP 2250",
        "provision": "annual deductible",
        "network": "in-network",
        "population": "team member only",
    }
```

- [ ] **Step 3: Run inventory tests and confirm failure**

Run: `uv run pytest tests/test_inventory.py -v`
Expected: FAIL because `inventory.py` does not exist.

- [ ] **Step 4: Implement heading hierarchy and taxonomy matching**

Treat short, high-font, title-cased or uppercase lines as heading candidates; exclude repeated headers/footers appearing on at least 40% of pages. Normalize vocabulary using a versioned map containing medical, prescription, dental, vision, HSA/HRA/FSA, eligibility, life/AD&D, disability, accident, critical illness, hospital indemnity, retirement, PTO/leave, and enrollment terms.

- [ ] **Step 5: Implement fact extraction**

Parse currencies, percentages, dates, ranges, counts, plan and vendor names, eligibility phrases, network qualifiers, negation, `only`, `except`, `after deductible`, and footnotes. Normalize values without discarding the original string.

```python
def normalize_amount(raw: str) -> str:
    value = Decimal(raw.replace("$", "").replace(",", "").strip())
    return f"{value.normalize()} USD"
```

Build table facts from a cartesian address of section, table ID, row label, column labels, and cell coordinates. Normalize footnotes by body text so renumbering alone does not create a benefit change.

- [ ] **Step 6: Add tests for qualifiers and footnote renumbering**

Test `20% after deductible`, `$500 individual / $1,000 family`, ages `13+`, `except HSA plans`, and semantically identical footnotes numbered `1/2` in opposite order.

- [ ] **Step 7: Run and commit inventory**

Run: `uv run pytest tests/test_inventory.py -v`
Expected: PASS.

```bash
git add src/benefits_compare/inventory.py tests/test_inventory.py
git commit -m "feat: inventory benefit sections and facts"
```

---

### Task 5: Recall-First Section and Provision Alignment

**Files:**
- Create: `src/benefits_compare/align.py`
- Create: `tests/test_align.py`

**Interfaces:**
- Consumes: two `DocumentInventory` values.
- Produces: `align_inventories(...) -> list[SectionAlignment]` with scores, signals, status, and absence-search terms.

- [ ] **Step 1: Write failing alignment tests**

```python
def test_renamed_and_moved_sections_align() -> None:
    old = inventory(section("Prescription Drug Coverage", page=9, facts=["MaxorPlus"]))
    new = inventory(section("Pharmacy Benefits", page=15, facts=["VytlOne", "pharmacy"]))
    [match] = align_inventories(old, new)
    assert match.status is AlignmentStatus.MATCHED
    assert match.old_section_id == "old-prescription"
    assert match.new_section_id == "new-pharmacy"


def test_ambiguous_alignment_is_not_forced() -> None:
    matches = align_inventories(one_old_two_equal_new(), two_equal_new())
    assert matches[0].status is AlignmentStatus.AMBIGUOUS
```

- [ ] **Step 2: Run alignment tests and confirm failure**

Run: `uv run pytest tests/test_align.py -v`
Expected: FAIL because `align.py` does not exist.

- [ ] **Step 3: Implement deterministic scoring**

Compute a weighted score: normalized heading token similarity 35%, taxonomy/category agreement 25%, plan/vendor entity overlap 20%, fact-label overlap 15%, neighboring-section consistency 5%. Use stable greedy matching sorted by descending score and IDs. Require score `>=0.72`; mark ambiguous when the top-two margin is `<0.08`.

```python
score = 0.35 * heading + 0.25 * category + 0.20 * entities + 0.15 * labels + 0.05 * neighbors
```

- [ ] **Step 4: Implement unmatched and absence-search records**

Every section receives exactly one disposition: `matched`, `ambiguous`, `old_only`, or `new_only`. For unmatched sections, store normalized heading tokens, category aliases, plan/vendor entities, and exact phrases used in the opposite-document search.

- [ ] **Step 5: Add coverage invariant tests**

Assert that every old and new section ID appears exactly once, page movement does not lower a match, and empty benefit-bearing inventories cannot produce complete alignment coverage.

- [ ] **Step 6: Run and commit alignment**

Run: `uv run pytest tests/test_align.py -v`
Expected: PASS.

```bash
git add src/benefits_compare/align.py tests/test_align.py
git commit -m "feat: align reordered benefits provisions"
```

---

### Task 6: Deterministic Diff and Broker Rubric

**Files:**
- Create: `src/benefits_compare/diff.py`
- Create: `src/benefits_compare/rubric.py`
- Create: `tests/test_diff.py`
- Create: `tests/test_rubric.py`

**Interfaces:**
- Consumes: inventories and alignments.
- Produces: `detect_changes(...) -> list[CandidateFinding]`, `baseline_materiality(candidate) -> Materiality`.

- [ ] **Step 1: Write failing numeric and qualifier tests**

```python
def test_premium_change_preserves_all_dimensions() -> None:
    [candidate] = detect_fixture_change("$606", "$611")
    assert candidate.change_type is ChangeType.NUMERIC_CHANGED
    assert candidate.old_value == "$606"
    assert candidate.new_value == "$611"
    assert candidate.affected_population == "full-time, salary < $50k, family, PPO 1250"


def test_negation_change_is_emitted() -> None:
    [candidate] = detect_text_change("referral is not required", "referral is required")
    assert candidate.change_type is ChangeType.QUALIFIER_CHANGED
```

- [ ] **Step 2: Write failing addition/removal and footnote tests**

```python
def test_added_benefit_requires_positive_and_absence_evidence() -> None:
    [candidate] = detect_added_section("Oshi Health")
    assert candidate.change_type is ChangeType.ADDED
    assert candidate.new_evidence_ids
    assert "absence-search" in candidate.detector_sources


def test_footnote_number_swap_is_non_material() -> None:
    assert detect_changes(*renumbered_equal_footnotes()) == []
```

- [ ] **Step 3: Run diff tests and confirm failure**

Run: `uv run pytest tests/test_diff.py tests/test_rubric.py -v`
Expected: FAIL because the modules do not exist.

- [ ] **Step 4: Implement fact matching and typed deltas**

Match facts within aligned sections using normalized label, full context, value type, and evidence location. Emit `numeric_changed`, `text_changed`, `qualifier_changed`, `added`, `removed`, and `entity_changed`. Candidate IDs are SHA-256 prefixes over category, context, old value, and new value so repeated runs are stable.

- [ ] **Step 5: Implement baseline materiality rules**

Encode deterministic lower bounds, not final model judgments:

```python
RULES = (
    Rule(tags={"coverage_removed", "eligibility_loss", "plan_removed"}, floor=Materiality.CRITICAL),
    Rule(
        tags={"premium", "deductible", "coinsurance", "oop_max", "network", "funding_reduction"},
        floor=Materiality.HIGH,
    ),
    Rule(
        tags={"contribution_limit", "incentive", "procedure", "rollover"}, floor=Materiality.MEDIUM
    ),
    Rule(tags={"contact", "url", "vendor_rename"}, floor=Materiality.LOW),
)
```

Apply absolute amount, percentage direction, population, and benefit-type context. Never lower `coverage_removed`, `eligibility_loss`, or `plan_removed` based only on confidence.

- [ ] **Step 6: Add exhaustive detector tests**

Cover currency, percentage, date, range, modality (`may` to `must`), exception, vendor rename, network rename, plan addition/removal, and unchanged semantic footnotes.

- [ ] **Step 7: Run and commit deterministic comparison**

Run: `uv run pytest tests/test_diff.py tests/test_rubric.py -v`
Expected: PASS.

```bash
git add src/benefits_compare/diff.py src/benefits_compare/rubric.py tests/test_diff.py tests/test_rubric.py
git commit -m "feat: detect and prioritize benefits changes"
```

---

### Task 7: Constrained Gemini CLI Runner

**Files:**
- Create: `src/benefits_compare/gemini_cli.py`
- Create: `src/benefits_compare/resources/gemini-deny-tools.toml`
- Create: `tests/test_gemini_cli.py`
- Create: `tests/fixtures/gemini_success.json`
- Create: `tests/fixtures/gemini_error.json`

**Interfaces:**
- Consumes: `HarnessSettings`, `AssessmentPacket`.
- Produces: `GeminiCliRunner.preflight() -> GeminiPreflight`, `GeminiCliRunner.run(packet) -> PacketResult`.

- [ ] **Step 1: Add the deny-all policy**

```toml
[[rule]]
toolName = "*"
decision = "deny"
priority = 999
denyMessage = "Benefits comparison assessment is data-only; tools are disabled."

[[rule]]
toolName = "*"
mcpName = "*"
decision = "deny"
priority = 1000
denyMessage = "MCP tools are disabled for benefits comparison assessment."
```

- [ ] **Step 2: Capture the documented 0.46.0 JSON envelope as fixtures**

`gemini_success.json`:

```json
{"session_id":"00000000-0000-4000-8000-000000000001","response":"{\"packet_id\":\"p1\",\"findings\":[]}","stats":{"models":{}}}
```

`gemini_error.json`:

```json
{"session_id":"00000000-0000-4000-8000-000000000002","error":{"type":"QuotaError","message":"quota exhausted","code":429}}
```

- [ ] **Step 3: Write failing argument-vector and parsing tests**

```python
def test_runner_uses_flash_json_no_extensions_and_policy(fake_subprocess) -> None:
    runner = GeminiCliRunner(settings(), run_process=fake_subprocess)
    runner.run(packet("p1"))
    argv = fake_subprocess.calls[0].argv
    assert argv[:3] == ["gemini", "--model", "gemini-3.5-flash"]
    assert ["--output-format", "json"] == argv_slice(argv, "--output-format", 2)
    assert ["--extensions", "none"] == argv_slice(argv, "--extensions", 2)
    assert "--policy" in argv and "--session-id" in argv and "--skip-trust" in argv
    assert fake_subprocess.calls[0].shell is False
    workspace_settings = json.loads(
        fake_subprocess.calls[0].cwd.joinpath(".gemini/settings.json").read_text()
    )
    assert workspace_settings["billing"]["overageStrategy"] == "never"
    assert workspace_settings["general"]["plan"]["modelRouting"] is False


def test_quota_error_is_incomplete_not_empty(fake_subprocess_error) -> None:
    result = GeminiCliRunner(settings(), run_process=fake_subprocess_error).run(packet("p1"))
    assert result.complete is False
    assert result.error_code == "quota_exhausted"
```

- [ ] **Step 4: Run runner tests and confirm failure**

Run: `uv run pytest tests/test_gemini_cli.py -v`
Expected: FAIL because `GeminiCliRunner` does not exist.

- [ ] **Step 5: Implement preflight**

Resolve `gemini` with `shutil.which`, run `gemini --version`, require semantic version `>=0.46.0`, reject prohibited credential environment variables, and execute a no-document JSON probe pinned to `gemini-3.5-flash`. Record auth/model failure without inspecting `~/.gemini` credentials. The live probe test is marked `@pytest.mark.live_gemini` and excluded from default tests.

- [ ] **Step 6: Implement packet execution and cleanup**

Create `.gemini/settings.json` inside the isolated working directory with this exact content so workspace settings disable paid credit use, plan-model routing, and usage statistics for the run:

```json
{
  "billing": {"overageStrategy": "never"},
  "general": {"plan": {"modelRouting": false}},
  "privacy": {"usageStatisticsEnabled": false}
}
```

Build the subprocess argument vector directly:

```python
argv = [
    settings.gemini_executable,
    "--model",
    settings.gemini_model,
    "--prompt",
    "Return only assessment JSON for the request supplied on stdin.",
    "--output-format",
    "json",
    "--approval-mode",
    "plan",
    "--extensions",
    "none",
    "--policy",
    str(policy_path),
    "--session-id",
    str(session_id),
    "--skip-trust",
]
completed = subprocess.run(
    argv,
    input=packet.model_dump_json(),
    text=True,
    shell=False,
    cwd=temp_dir,
    timeout=settings.packet_timeout_seconds,
    capture_output=True,
)
```

Parse the outer object keys `session_id`, `response`, `stats`, `error`, and `warnings`; then parse `response` as JSON. In `finally`, call `subprocess.run([settings.gemini_executable, "--delete-session", str(session_id)], cwd=temp_dir, shell=False, timeout=30, capture_output=True, text=True)`. Return a privacy warning when deletion fails. Never include prompt content in exceptions or logs.

- [ ] **Step 7: Test timeout, malformed outer JSON, model mismatch, and cleanup failure**

Assert each produces an incomplete `PacketResult` with a stable error code and no false empty assessment.

- [ ] **Step 8: Run and commit the runner**

Run: `uv run pytest tests/test_gemini_cli.py -v`
Expected: PASS without making a live Gemini request.

```bash
git add src/benefits_compare/gemini_cli.py src/benefits_compare/resources/gemini-deny-tools.toml tests/test_gemini_cli.py tests/fixtures/gemini_*.json
git commit -m "feat: add constrained Gemini CLI runner"
```

---

### Task 8: Bounded Assessment Packets and Schema Repair

**Files:**
- Create: `src/benefits_compare/assess.py`
- Create: `src/benefits_compare/resources/assess.md`
- Create: `src/benefits_compare/resources/repair.md`
- Create: `tests/test_assess.py`

**Interfaces:**
- Consumes: inventories, alignments, candidates, `GeminiCliRunner`.
- Produces: `build_packets(...)`, `assess_packets(...) -> AssessmentBatch`.

- [ ] **Step 1: Write the assessment prompt**

The prompt must state: review one packet only; account for every deterministic candidate; add missed substantive changes; use only supplied evidence IDs; separate observed change from potential impact; never infer governing-plan truth; output one JSON object matching the supplied schema; retain low-confidence high-impact findings for investigation.

- [ ] **Step 2: Write failing packet-boundary tests**

```python
def test_packets_never_cross_top_level_benefit_sections() -> None:
    packets = build_packets(old_inventory(), new_inventory(), alignments(), candidates())
    assert all(packet.top_level_section for packet in packets)
    assert {c.finding_id for p in packets for c in p.candidates} == {
        c.finding_id for c in candidates()
    }


def test_oversized_section_splits_on_subsection_boundary() -> None:
    packets = build_packets(*oversized_medical_fixture(), max_serialized_chars=40_000)
    assert len(packets) > 1
    assert all(len(p.model_dump_json()) <= 40_000 for p in packets)
```

- [ ] **Step 3: Run assessment tests and confirm failure**

Run: `uv run pytest tests/test_assess.py -v`
Expected: FAIL because `assess.py` does not exist.

- [ ] **Step 4: Implement deterministic packet construction**

Sort by top-level category, old/new page, alignment ID, and candidate ID. Include the rubric subset, candidate checklist, evidence dictionary, absence-search record, response JSON schema, and packet coverage counters. Split only between subsections or table row groups; never split a row from its headers or footnotes.

- [ ] **Step 5: Implement assessment and one repair attempt**

Call the runner once. If outer execution succeeded but the inner response fails Pydantic validation, issue exactly one repair packet containing the validation errors and original response, without source material beyond the original packet. A second failure marks the packet incomplete.

- [ ] **Step 6: Implement recall-preserving merge**

Merge model findings with deterministic candidates by stable evidence/value signature. Never delete a deterministic candidate because the model omitted or rejected it. Record contributing detector IDs and model packet IDs.

- [ ] **Step 7: Add omission and malformed-schema tests**

Test that omitted candidates remain, one repair is attempted, repeated invalid output becomes incomplete, and candidate ordering is stable.

- [ ] **Step 8: Run and commit assessment**

Run: `uv run pytest tests/test_assess.py -v`
Expected: PASS.

```bash
git add src/benefits_compare/assess.py src/benefits_compare/resources/assess.md src/benefits_compare/resources/repair.md tests/test_assess.py
git commit -m "feat: orchestrate bounded materiality assessment"
```

---

### Task 9: Evidence Verification and Completeness Accounting

**Files:**
- Create: `src/benefits_compare/verify.py`
- Create: `tests/test_verify.py`

**Interfaces:**
- Consumes: two inventories and `AssessmentBatch`.
- Produces: `verify_findings(...) -> VerificationResult`.

- [ ] **Step 1: Write failing evidence-support tests**

```python
def test_unsupported_high_finding_is_rejected() -> None:
    result = verify_findings(old_inventory(), new_inventory(), batch_claiming("$999"))
    assert result.findings == ()
    assert result.issues[0].code == "unsupported_new_value"
    assert result.complete is False


def test_table_evidence_requires_full_context() -> None:
    result = verify_findings(*finding_missing_salary_band())
    assert result.issues[0].code == "incomplete_table_context"
```

- [ ] **Step 2: Write failing completeness tests**

```python
def test_failed_packet_forces_incomplete() -> None:
    result = verify_findings(old_inventory(), new_inventory(), batch_with_failed_packet())
    assert result.complete is False
    assert result.coverage.failed_packet_ids == ("packet-medical-2",)


def test_removal_requires_document_wide_absence_search() -> None:
    result = verify_findings(*removal_without_absence_record())
    assert result.issues[0].code == "missing_absence_search"
```

- [ ] **Step 3: Run verifier tests and confirm failure**

Run: `uv run pytest tests/test_verify.py -v`
Expected: FAIL because `verify.py` does not exist.

- [ ] **Step 4: Implement exact and normalized support checks**

Resolve every evidence ID, verify original and normalized values against excerpts/cells, require old evidence for changed/removed values and new evidence for changed/added values, and require full table dimension context for any table-derived claim.

- [ ] **Step 5: Implement coverage ledger**

Account for every source page, benefit section, alignment, deterministic candidate, model packet, and assessed finding. `complete` requires no image-only page, no unresolved benefit-bearing alignment, no failed packet, and no Critical/High verification failure. Warnings may yield `complete_with_warnings`; missing required coverage yields `incomplete`.

- [ ] **Step 6: Run and commit verification**

Run: `uv run pytest tests/test_verify.py -v`
Expected: PASS.

```bash
git add src/benefits_compare/verify.py tests/test_verify.py
git commit -m "feat: verify findings and comparison coverage"
```

---

### Task 10: Audit Artifacts and Broker Review Report

**Files:**
- Create: `src/benefits_compare/report.py`
- Create: `tests/test_report.py`

**Interfaces:**
- Consumes: `PipelineResult`.
- Produces: `write_artifacts(...) -> ArtifactPaths`.

- [ ] **Step 1: Write failing artifact tests**

```python
def test_report_writes_required_artifacts(tmp_path: Path) -> None:
    paths = write_artifacts(complete_result(), tmp_path)
    assert paths.findings.name == "findings.json"
    assert paths.broker_review.name == "broker-review.md"
    assert paths.run.name == "run.json"
    assert paths.evidence.is_dir()


def test_incomplete_report_cannot_say_no_material_changes(tmp_path: Path) -> None:
    text = write_artifacts(incomplete_empty_result(), tmp_path).broker_review.read_text()
    assert "INCOMPLETE" in text
    assert "No material changes found" not in text
```

- [ ] **Step 2: Run report tests and confirm failure**

Run: `uv run pytest tests/test_report.py -v`
Expected: FAIL because `report.py` does not exist.

- [ ] **Step 3: Implement atomic JSON writers**

Write to sibling temporary files, `fsync`, then `Path.replace`. Serialize all candidates to `findings.json`; serialize hashes, versions, settings without credentials, coverage, warnings, failures, model stats, and data classification to `run.json`; write page inventory, tables, alignments, and absence searches under `evidence/`.

- [ ] **Step 4: Implement Markdown ordering and content**

Begin with run status and coverage. Sort by Critical, High, Medium, Low; then evidence status `conflicting`, `partial`, `complete`; then ascending confidence. Each finding includes category, old/new values, affected population, potential impact, evidence pages, confidence, evidence status, and unchecked broker disposition boxes.

Include these fixed notices:

```markdown
> Internal broker review only. Confirm every finding before external reuse.
> Benefits booklets are summaries; governing plan documents control where they differ.
```

- [ ] **Step 5: Test Non-material filtering and escaping**

Assert Non-material candidates remain in JSON but not Markdown, excerpts cannot inject headings, and output paths cannot escape the requested directory.

- [ ] **Step 6: Run and commit reporting**

Run: `uv run pytest tests/test_report.py -v`
Expected: PASS.

```bash
git add src/benefits_compare/report.py tests/test_report.py
git commit -m "feat: write broker review and audit artifacts"
```

---

### Task 11: End-to-End Pipeline and CLI

**Files:**
- Create: `src/benefits_compare/pipeline.py`
- Create: `src/benefits_compare/cli.py`
- Create: `tests/test_pipeline.py`
- Create: `tests/test_cli.py`

**Interfaces:**
- Consumes: every stable stage interface.
- Produces: `run_comparison(...) -> PipelineResult`, `main(argv: Sequence[str] | None = None) -> int`.

- [ ] **Step 1: Write failing orchestration tests with a fake runner**

```python
def test_pipeline_runs_stages_in_order(tmp_path: Path) -> None:
    runner = FakeGeminiRunner(valid_assessment())
    result = run_comparison(request_for_fixture_pair(tmp_path), runner)
    assert result.stage_order == (
        "preflight",
        "ingest",
        "inventory",
        "align",
        "diff",
        "assess",
        "verify",
        "report",
    )
    assert result.run_status is RunStatus.COMPLETE


def test_model_failure_propagates_to_run_status(tmp_path: Path) -> None:
    result = run_comparison(request_for_fixture_pair(tmp_path), FakeGeminiRunner.quota_failure())
    assert result.run_status is RunStatus.INCOMPLETE


def test_repeated_runs_are_structurally_equivalent(tmp_path: Path) -> None:
    request = request_for_fixture_pair(tmp_path)
    first = run_comparison(request, FakeGeminiRunner(valid_assessment()))
    second = run_comparison(request, FakeGeminiRunner(valid_assessment()))
    assert structural_finding_view(first) == structural_finding_view(second)
```

- [ ] **Step 2: Run pipeline tests and confirm failure**

Run: `uv run pytest tests/test_pipeline.py -v`
Expected: FAIL because `pipeline.py` does not exist.

- [ ] **Step 3: Implement orchestration with stage snapshots**

Validate inputs before creating output artifacts. After approval, run each stage once and write recoverable stage snapshots under a run-specific temporary directory. Convert known stage exceptions into structured failure records; re-raise `KeyboardInterrupt` after writing incomplete run metadata.

- [ ] **Step 4: Write failing CLI tests**

```python
def test_cli_requires_explicit_classification(capsys) -> None:
    code = main(["--old", "old.pdf", "--new", "new.pdf", "--output", "out"])
    assert code == 2
    assert "--data-classification" in capsys.readouterr().err


def test_cli_exit_codes(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("benefits_compare.cli.run_comparison", lambda *_: incomplete_result())
    assert main(valid_args(tmp_path)) == 3
```

- [ ] **Step 5: Implement CLI and stable exit codes**

Use `argparse`. Exit `0` for `complete`, `1` for `complete_with_warnings`, `2` for usage/preflight rejection, and `3` for `incomplete`. Print artifact paths only after successful writes. Never print credentials, full prompts, or high-risk scan matches.

- [ ] **Step 6: Add `--model` guardrail**

Accept `--model gemini-3.5-flash` for explicitness but reject values containing `pro`, `auto`, or a non-Flash identifier in version 1. Record the chosen model.

- [ ] **Step 7: Run CLI and pipeline tests**

Run: `uv run pytest tests/test_pipeline.py tests/test_cli.py -v`
Expected: PASS.

- [ ] **Step 8: Commit orchestration**

```bash
git add src/benefits_compare/pipeline.py src/benefits_compare/cli.py tests/test_pipeline.py tests/test_cli.py
git commit -m "feat: orchestrate booklet comparison CLI"
```

---

### Task 12: Thin Codex Skill and Operator Documentation

**Files:**
- Create: `skills/benefits-booklet-compare/SKILL.md`
- Create: `README.md`
- Create: `tests/test_skill_contract.py`

**Interfaces:**
- Consumes: installed `benefits-compare` command and its artifact contract.
- Produces: operator workflow only; no duplicated comparison logic.

- [ ] **Step 1: Write failing skill-contract tests**

```python
def test_skill_contains_required_evidence_boundaries() -> None:
    text = Path("skills/benefits-booklet-compare/SKILL.md").read_text()
    for phrase in ("--old", "--new", "--data-classification", "incomplete", "broker confirmation"):
        assert phrase in text
    assert "GEMINI_API_KEY" not in text
```

- [ ] **Step 2: Run the skill test and confirm failure**

Run: `uv run pytest tests/test_skill_contract.py -v`
Expected: FAIL because the skill is absent.

- [ ] **Step 3: Write the operating skill**

The skill must: check input intent and classification; show the exact command; check `run.json` status first; prioritize Critical/High; investigate partial/conflicting evidence; never reinterpret incomplete coverage as absence; require broker confirmation; cite PDF pages; and avoid client-ready language.

- [ ] **Step 4: Write README setup and authentication**

Document `uv sync`, `gemini --version`, interactive `gemini` then **Sign in with Google**, `/stats model`, explicit `gemini-3.5-flash`, and the comparison command. State that the personal Mac and personal AI Pro account require employer approval for nonpublic employer documents. Document all exit codes and artifacts.

- [ ] **Step 5: Run and commit documentation tests**

Run: `uv run pytest tests/test_skill_contract.py -v`
Expected: PASS.

```bash
git add skills/benefits-booklet-compare/SKILL.md README.md tests/test_skill_contract.py
git commit -m "docs: add benefits comparison operating skill"
```

---

### Task 13: Old National Gold Set and End-to-End Acceptance Gate

**Files:**
- Create: `benchmarks/old-national-2025-2026/gold.json`
- Create: `benchmarks/old-national-2025-2026/README.md`
- Create: `tests/test_benchmark.py`

**Interfaces:**
- Consumes: the two untracked PDFs under `data/`, `run_comparison`, and a fake or live Gemini runner.
- Produces: versioned expected findings and recall/unsupported-claim metrics.

- [ ] **Step 1: Create the provisional gold-set schema and seed anchors**

Add explicit entries for these independently observed changes, each with category, materiality, old/new value, affected population, and old/new PDF pages:

- Medical premiums changed across plan, salary band, employment class, and coverage tier tables: old PDF page 18, new PDF page 20.
- Healthcare FSA limit `$3,300` to `$3,400`: old PDF pages 4 and 25, new PDF pages 4 and 27.
- Dependent Care FSA limit `$5,000` to `$7,500`: old PDF pages 4, 25, and 26; new PDF pages 4, 27, and 28.
- FSA carryover `$660` to `$680`: old PDF pages 4, 25, and 26; new PDF pages 4, 27, and 28.
- Parking and transit monthly limits `$325` to `$340`: old PDF pages 4 and 25, new PDF pages 4 and 27.
- Employee HSA contribution limits changed from `$3,800/$7,550` to `$3,900/$7,750`; employer HSA funding remained `$500/$1,000`: old PDF page 19, new PDF page 21.
- Carrum Health added: new PDF pages 3 and 13, plus document-wide absence evidence from the old booklet.
- Oshi Health added: new PDF pages 3 and 14, plus document-wide absence evidence from the old booklet.
- MaxorPlus renamed VytlOne with stated network continuity: old PDF pages 9 and 10, new PDF pages 4 and 10.
- No-cost maintenance medication statement added: new PDF page 4, plus document-wide absence evidence from the old booklet.
- Medical deductible footnote numbers changed while embedded/non-embedded meanings stayed substantively the same: old PDF page 8, new PDF page 9; this is a Non-material negative control.

Mark the file `review_status: provisional_machine_assisted` and state that an insurance SME must change it to `sme_reviewed` before the benchmark is treated as business ground truth.

- [ ] **Step 2: Write failing benchmark metric tests**

```python
def test_gold_recall_gates(sample_result, gold) -> None:
    metrics = score_against_gold(sample_result, gold)
    assert metrics.recall["critical"] == 1.0
    assert metrics.recall["high"] == 1.0
    assert metrics.recall["medium"] >= 0.95
    assert metrics.unsupported_reported["critical"] == 0
    assert metrics.unsupported_reported["high"] == 0
```

- [ ] **Step 3: Implement scoring in the benchmark test module**

Match expected and actual findings by category, normalized affected-population dimensions, normalized old/new values, and evidence-page overlap. Report extra plausible findings separately as review burden; do not fail recall merely because extras exist.

- [ ] **Step 4: Add deterministic sample extraction assertions**

Without calling Gemini, assert 38 old pages, 40 new pages, stable hashes recorded from the files present at test time, table extraction on medical-summary and premium pages, and no image-only required page. Skip with an explicit message if either sample PDF is absent.

- [ ] **Step 5: Run the offline acceptance suite**

Run: `uv run pytest -m "not live_gemini" --cov=benefits_compare --cov-report=term-missing`
Expected: all tests PASS; Critical/High verification and failure-state modules have branch coverage.

- [ ] **Step 6: Run the opt-in live Gemini acceptance**

Run only after confirming personal Google AI Pro authentication and approved document classification:

```bash
uv run pytest -m live_gemini tests/test_benchmark.py -v
```

Expected: terminal status `complete` or an explicitly diagnosed `incomplete`; never a false clean result. A complete result must meet the recall gates.

- [ ] **Step 7: Commit benchmark metadata but not the source PDFs**

```bash
git add benchmarks/old-national-2025-2026/gold.json benchmarks/old-national-2025-2026/README.md tests/test_benchmark.py
git commit -m "test: add benefits comparison gold benchmark"
```

---

### Task 14: Final Quality Gate

**Files:**
- Modify only files that fail the checks below.

**Interfaces:**
- Consumes: complete implementation.
- Produces: verified, clean branch ready for review.

- [ ] **Step 1: Run formatting and static checks**

Run: `uv run ruff format --check . && uv run ruff check .`
Expected: PASS.

- [ ] **Step 2: Run the complete offline suite**

Run: `uv run pytest -m "not live_gemini" -v`
Expected: PASS with no network or Gemini calls.

- [ ] **Step 3: Verify the installed toolchain**

Run: `python3 --version && uv --version && pdftotext -v && gemini --version`
Expected: Python 3.12-3.14, `uv` available, Poppler available, Gemini CLI `>=0.46.0`.

- [ ] **Step 4: Verify subscription guardrails without sending booklet data**

Run the harness preflight against a generated public synthetic PDF pair. Expected: it confirms cached Google login and `gemini-3.5-flash`, shows no API-key/Vertex path, and either succeeds or reports a specific authentication/quota failure.

- [ ] **Step 5: Inspect generated artifacts**

For the synthetic run, open `run.json`, `findings.json`, `broker-review.md`, and `evidence/`. Confirm hashes, model/CLI versions, classification, coverage, citations, and session cleanup status. Confirm no raw OAuth material or full model prompt is stored.

- [ ] **Step 6: Confirm repository scope**

Run: `git status --short && git diff --check && git log --oneline --decorate -15`
Expected: no unintended source-PDF additions, no whitespace errors, and one focused commit per completed task.

- [ ] **Step 7: Commit only necessary quality fixes**

If Step 1-6 required tracked-file corrections:

```bash
git add -u
git commit -m "chore: satisfy final harness quality gate"
```

If no correction was required, do not create an empty commit.
