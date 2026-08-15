# Benefits Booklet Comparison Harness Design

**Status:** Approved design, pending review of this written specification
**Date:** 2026-08-15
**Primary user:** Insurance broker advising an employer
**Review posture:** Recall first; broker confirmation required

## 1. Purpose

Build a local harness that enables an economical, lower-tier language model to compare two employee benefits booklets and identify plausible material changes. The harness must reflect broker review practices: prioritize changes to coverage, employee cost, employer funding, eligibility, plan design, networks, exclusions, and other provisions that could affect the employer or plan members.

The harness is an internal reviewer assistant, not a legal opinion or a client-ready report generator. It may return extra plausible findings to protect recall. It must never convert incomplete processing into a conclusion that no material changes exist.

The initial reference documents are:

- `data/old-national-2025-new-hire-benefits-guide.pdf`
- `data/old-national-2026-new-hire-benefits-guide.pdf`

These guides demonstrate the problems the harness must handle: sections move between pages, new programs appear, vendors are renamed, numeric tables change, contribution limits change, and editorial text changes alongside substantive terms.

## 2. Goals

Version 1 will:

1. Compare exactly two local, text-bearing PDF benefits booklets supplied explicitly by the user.
2. Maximize recall of plausible material changes, especially Critical and High changes.
3. Preserve page-level evidence and table context for every reported finding.
4. Use deterministic scripts for exhaustive extraction, numeric comparison, orchestration, and verification.
5. Use a configurable economical model for bounded semantic tasks rather than whole-document comparison.
6. Produce a structured audit artifact and an internal broker-review report.
7. Make uncertainty, missing evidence, and incomplete processing visible.
8. Run comfortably on an Apple Silicon MacBook Air without requiring high-memory local inference.
9. Expose a stable CLI and a thin Codex skill that guides model-assisted operation.

## 3. Non-goals

Version 1 will not:

- Replace review of a Summary Plan Description, Summary of Benefits and Coverage, insurance certificate, amendment, rate sheet, or other governing document.
- Declare legal or regulatory compliance.
- Reconcile conflicting provisions across multiple document types.
- Compare more than one old/new pair in a single run.
- Automatically pair documents found in a directory.
- Generate client-facing advice, employee recommendations, or a final renewal presentation.
- Automatically OCR image-only PDFs. It will detect insufficient text coverage and mark the run incomplete.
- Treat every annual indexed amount, vendor rename, contact change, or editorial revision as material without applying the broker rubric.
- Maintain a document database or silently retain source content.

## 4. User Interface

The primary entry point is a deterministic command-line interface:

```bash
benefits-compare \
  --old <old.pdf> \
  --new <new.pdf> \
  --output <directory>
```

The command requires explicit `--old` and `--new` paths. It validates that they are distinct readable PDFs before starting. Provider selection and model settings come from configuration and environment variables rather than being embedded in documents or prompts.

A thin `SKILL.md` wrapper will instruct a lower-tier model to:

1. Validate the requested inputs and output directory.
2. Run the comparison command.
3. Inspect run status before interpreting findings.
4. Review Critical and High findings first.
5. Investigate low-confidence, conflicting, or partially evidenced findings.
6. Require broker confirmation before reusing findings in external communication.
7. Report an incomplete run truthfully.

The skill is an operational wrapper. Business logic remains in testable scripts.

## 5. Architecture

The selected architecture is a deterministic evidence pipeline with constrained language-model review.

### 5.1 Pipeline stages

1. **Ingest**
   - Validate both PDFs.
   - Record cryptographic hashes, filenames, page counts, and extraction metadata.
   - Extract page-aware text, layout information, and tables locally.
   - Detect pages with insufficient or unusable text.

2. **Inventory**
   - Identify benefit sections and subsections.
   - Extract plan names, coverage tiers, employee classes, network status, carriers, administrators, monetary values, percentages, limits, dates, exclusions, qualifiers, and footnotes.
   - Preserve each fact's source page and surrounding heading hierarchy.

3. **Align**
   - Match old and new sections and provisions even when headings, order, or pagination changed.
   - Use deterministic signals first: normalized headings, benefit vocabulary, plan identifiers, table headers, and stable named entities.
   - Use the model only to resolve ambiguous candidate alignments.
   - Preserve unmatched sections as addition/removal candidates.

4. **Diff**
   - Detect numeric, percentage, date, named-entity, negation, modality, addition, removal, and bounded-text changes.
   - Compare table cells only with their full row and column context.
   - Emit candidates without deciding that they are material.

5. **Assess**
   - Send one bounded aligned section at a time to the configured model.
   - Supply structured extraction, deterministic deltas, evidence identifiers, and the broker rubric.
   - Ask the model to identify missed substantive changes, classify materiality, and explain potential broker impact.
   - Require strict schema-conforming JSON.

6. **Verify**
   - Check that cited evidence supports each old and new value.
   - Confirm that table values retain plan, tier, network, salary band, and population context.
   - For additions and removals, require both positive evidence on one side and a documented search/alignment record for the other side.
   - Run coverage and completeness checks before assigning final run status.

7. **Report**
   - Deduplicate findings without discarding contributing evidence.
   - Sort the review report by materiality, evidence status, and confidence.
   - Write structured results, a broker-readable report, evidence artifacts, and run metadata.

### 5.2 Why this architecture

A whole-document LLM prompt is simple but unreliable for dense tables, exhaustive enumeration, citations, and omission detection. A complete normalized benefits schema would support stronger long-term analytics but is too broad and brittle for version 1. The selected hybrid gives scripts responsibility for completeness and evidence handling while reserving model capacity for semantic alignment and impact interpretation.

## 6. Component Boundaries

Each component has one stable responsibility:

- **PDF extractor:** turns a PDF into page-aware text blocks and tables; it does not compare documents.
- **Document inventory builder:** converts extracted content into benefit-oriented sections and facts; it does not assign materiality.
- **Aligner:** creates old/new section and provision pairs with alignment scores and search records.
- **Deterministic differ:** emits typed change candidates with evidence references.
- **Model adapter:** presents a provider-neutral request/response contract and handles provider-specific calls.
- **Assessment orchestrator:** constructs bounded packets, validates model output, retries malformed responses, and records failed coverage.
- **Evidence verifier:** tests whether findings are supported by extracted source evidence.
- **Report writer:** renders validated results without changing their substance.
- **CLI:** coordinates stages, configuration, exit status, and artifact paths.
- **Codex skill:** teaches an agent how to operate the CLI and respect evidence and review boundaries.

Internal representations and model providers may change without changing the CLI or finding contract.

## 7. Broker Materiality Rubric

Every candidate is assigned one primary category and may carry secondary tags.

### 7.1 Categories

- **Coverage:** covered services, added or removed benefits, exclusions, limitations, prior authorization, visit/day limits, and preventive-care rules.
- **Employee cost:** premiums, deductibles, copays, coinsurance, out-of-pocket maximums, prescription tiers, surcharges, and discounts.
- **Employer funding:** HSA/HRA contributions, credits, subsidies, matches, and incentive amounts.
- **Eligibility and enrollment:** employee classes, dependent definitions, waiting periods, effective dates, deadlines, evidence-of-insurability rules, and qualifying events.
- **Plan and network:** plan options, carrier or administrator, provider or pharmacy network, formulary, service area, and out-of-network treatment.
- **Income protection and accumulation:** life and AD&D amounts, disability replacement, retirement contributions, vesting, PTO, leave, and rollover limits.
- **Operational terms:** claims contacts, enrollment channels, URLs, and procedural instructions.
- **Legal context:** governing-document disclaimers and language changing rights, obligations, or interpretive priority.

### 7.2 Materiality tiers

- **Critical:** probable loss of coverage, materially greater member exposure, eligibility loss, removed plan, or changed governing limitation.
- **High:** meaningful premium or cost-sharing change, employer-funding reduction, network or carrier change, or major added/removed benefit.
- **Medium:** changed limits, procedures, contribution caps, incentives, or terms that may affect a subset of members.
- **Low:** administrative, wording, branding, or contact changes with plausible operational relevance.
- **Non-material:** formatting or wording-only change with no identified substantive effect.

The harness retains all plausible Low through Critical findings. Non-material candidates remain in the audit JSON but are omitted from the main broker report unless requested.

Materiality is contextual. The harness considers absolute and percentage change, affected population, benefit type, direction of change, member exposure, and whether the term conditions access to coverage. A numerical threshold alone cannot determine severity.

## 8. Finding and Evidence Contract

Each candidate finding contains at least:

- `finding_id`
- `benefit_category`
- `secondary_tags`
- `change_type`
- `materiality`
- `old_value`
- `new_value`
- `old_evidence`
- `new_evidence`
- `affected_population`
- `broker_impact`
- `confidence`
- `evidence_status`
- `review_status`
- `detector_sources`
- `verification_notes`

Evidence references include:

- Source filename and document hash
- PDF page number
- Printed page number when reliably detected
- Section and subsection headings
- Exact bounded excerpt or table cell
- Table row and column labels when applicable
- Extraction method and evidence identifier

The status dimensions remain separate:

- **Confidence:** likelihood that the harness interpreted the supplied evidence correctly.
- **Materiality:** potential employer or member impact.
- **Evidence status:** `complete`, `partial`, `conflicting`, or `missing`.
- **Review status:** `unreviewed`, `confirmed`, `dismissed`, or `needs_investigation`.

A high-materiality, low-confidence finding is prominently queued for investigation; it is not suppressed.

An added or removed provision normally has direct evidence on only one side. Such a finding is permitted only when the other side includes a successful document-wide absence check plus section-alignment evidence. Absence is reported as searched absence, not metaphysical proof.

## 9. Model Harness Contract

The model never receives an unbounded instruction to compare entire PDFs. Each request packet contains:

- One aligned benefit section or a bounded subsection
- Structured old and new facts and tables
- Deterministic change candidates
- Stable evidence identifiers
- Relevant materiality rules
- A strict response schema
- A token budget and packet identifier

The model performs only these tasks:

1. Confirm or challenge the proposed alignment.
2. Identify substantive changes not present in deterministic candidates.
3. Classify candidates by category and materiality.
4. Describe potential broker impact using only supplied evidence.
5. Return evidence identifiers for every assertion.

The orchestrator validates the response schema and evidence references. Malformed output may be retried with a repair prompt. Repeated failure marks that packet incomplete rather than discarding it.

The provider adapter records provider, model identifier, prompt version, schema version, rubric version, and inference settings. It reads credentials from environment variables and never writes them to run artifacts. Model-specific code cannot leak into extraction, diffing, or reporting interfaces.

## 10. Recall and Hallucination Safeguards

Recall safeguards include:

- Deterministic detectors for amounts, percentages, dates, plan names, networks, negation, modality, and additions/removals.
- An inventory that requires every recognized section to receive an alignment disposition.
- A model checklist requiring disposition of every deterministic delta.
- A second bounded verification pass focused on omissions and unsupported conclusions.
- Packet splitting when a section exceeds the configured context budget.
- Coverage accounting for every page, section, table, candidate, and model packet.
- Retention of alternative alignments when confidence is insufficient.

Hallucination safeguards include:

- Evidence identifiers instead of free-form citations.
- Verification of quoted values against extracted text or cells.
- Rejection of findings whose evidence does not support the asserted change.
- Explicit separation of observed change, possible impact, and unresolved interpretation.
- No external domain assumptions unless they are part of the versioned rubric.

## 11. Run Status and Failure Semantics

The run has one of three terminal states:

- **complete:** all required pages and sections were processed, alignment coverage met its threshold, every required model packet completed, and verification passed.
- **complete_with_warnings:** coverage is complete, but non-fatal quality warnings require broker attention.
- **incomplete:** any required extraction, alignment, assessment, or verification coverage is missing.

`No material changes found` is allowed only for a `complete` run. It is prohibited for `complete_with_warnings` and `incomplete` runs.

Conditions that force `incomplete` include:

- Unreadable, encrypted, corrupt, or substantially image-only input
- Missing pages or extraction coverage below threshold
- Unresolved alignment for a benefit-bearing section
- Model refusal, truncation, rate limit, provider error, or repeated schema failure for a required packet
- Verification failure for a Critical or High finding
- Inability to write required audit artifacts

Diagnostics identify the failed stage, affected pages or packets, retry history, and safe next action. They do not claim negative evidence for work that did not run.

## 12. Outputs

The output directory contains:

- `findings.json`: all candidates, including Non-material items and full status fields.
- `broker-review.md`: internal review queue containing Low through Critical findings.
- `run.json`: input hashes, configuration, versions, coverage metrics, warnings, failures, and terminal status.
- `evidence/`: page inventory, extracted structures, alignment records, and bounded evidence used by findings.

The broker report begins with run status and coverage. Findings are ordered by materiality, then incomplete/conflicting evidence, then confidence. Each finding shows old and new values, potential impact, affected population, source pages, and a broker disposition field.

The report carries these boundaries prominently:

- The source booklet is a summary and may defer to governing documents.
- Findings are internal and require broker confirmation.
- Unresolved or incomplete evidence must not be presented as settled fact.

## 13. Privacy and Retention

PDF extraction, deterministic comparison, evidence verification, and artifact generation happen locally. Only bounded section packets are sent to the configured external model.

The harness:

- Writes outputs only to the user-specified directory.
- Does not create an internal document database.
- Does not store credentials.
- Avoids raw provider-response retention by default.
- Uses evidence identifiers in operational logs where full passages are unnecessary.
- Records enough request metadata for reproducibility without exposing secrets.

Provider data-handling suitability remains an organizational configuration decision. The harness cannot assert that an external provider is approved for sensitive or regulated content.

## 14. Validation Strategy

### 14.1 Unit tests

Unit tests cover:

- PDF and printed-page references
- Currency, percentage, date, range, and limit parsing
- Table row and column context
- Heading normalization and section alignment
- Negation and modality changes
- Materiality-rule application
- Finding and model-response schema validation
- Evidence verification
- Failure propagation and terminal run status

### 14.2 Synthetic fixtures

Small controlled fixtures cover:

- Renamed and reordered sections
- Merged or split tables
- Footnote-dependent values
- Added and removed provisions
- Changed qualifiers such as `not`, `only`, `except`, and `after deductible`
- OCR-like extraction noise
- Conflicting values within one booklet
- Truncated and malformed model responses

### 14.3 End-to-end benchmark

The Old National 2025/2026 pair becomes the initial end-to-end benchmark. A machine-assisted gold set will enumerate expected changes, evidence, category, and provisional materiality. The gold set is explicitly provisional until reviewed by an insurance subject-matter expert. SME corrections are versioned benchmark changes, not hidden prompt edits.

### 14.4 Acceptance gates

Version 1 must achieve:

- 100% recall for gold-set Critical and High findings.
- At least 95% recall for gold-set Medium findings.
- Valid source evidence for every reported material finding.
- Zero unsupported Critical or High claims in `broker-review.md`.
- Correct plan, tier, network, salary-band, and population context for every reported table value.
- `incomplete` status for required extraction or model-stage failures.
- Structurally equivalent findings for repeated runs with identical inputs and configuration, allowing explanatory wording differences.
- Successful execution on the target Apple Silicon MacBook Air without high-memory local inference.

Extra plausible findings do not fail the recall-first benchmark. They are measured separately as review burden. The benchmark reports candidate count, confirmed precision after SME review, and findings per booklet page so false-positive growth remains visible.

## 15. Design Decisions

The following decisions are final for version 1:

- Primary user: insurance broker advising an employer.
- Review posture: recall first.
- Document scope: booklet-to-booklet only.
- Input selection: explicit local `--old` and `--new` PDFs.
- Output audience: internal broker review, not client-ready communication.
- Core architecture: deterministic pipeline plus constrained model assessment.
- Interfaces: testable Python CLI plus thin Codex skill.
- Provider strategy: configurable adapter for an economical model such as Gemini Flash.
- Evidence standard: page-aware, table-context-preserving, and independently verified.
- Benchmark: editable gold set derived from the supplied sample pair.
- Completion semantics: failed coverage is incomplete, never negative evidence.

## 16. Future Extensions

Possible later work, outside this specification, includes OCR, multi-document reconciliation, employer-specific materiality policies, batch renewal portfolios, approved-provider redaction controls, client-ready summaries, spreadsheet exports, and longitudinal benefit analytics.
