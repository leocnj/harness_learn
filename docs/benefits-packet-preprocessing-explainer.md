# Benefits Booklet Packet Preprocessing

## Purpose

Gemini does not compare two entire benefits PDFs directly. The harness first uses deterministic local processing to convert the documents into small, evidence-complete comparison packets. Agy then sends each packet to the configured Gemini model for bounded semantic assessment.

```mermaid
flowchart LR
    A["Old PDF<br/>New PDF"] --> B["1. Local extraction<br/>text · tables · pages"]
    B --> C["2. Benefit inventories<br/>sections · facts · evidence IDs"]
    C --> D["3. Old ↔ New alignment<br/>match moved/renamed sections"]
    D --> E["4. Deterministic diff<br/>numeric · text · added · removed"]
    E --> F["5. Packet builder<br/>one benefit section at a time"]
    F --> G["Agy → Gemini<br/>semantic assessment"]
    G --> H["Local verification<br/>citations · coverage · completeness"]
```

## 1. Extract Page-Aware Evidence

Both PDFs are processed locally. For every extracted object, the harness retains:

- PDF and printed page numbers
- Section and subsection headings
- Exact text excerpt or table cell
- Table row and column labels
- Layout coordinates
- Extraction method
- Stable evidence ID
- Source-document hash

Example:

```yaml
evidence_id: new-p12-table2-row4-cell3
page: 12
section: Medical Premiums
row: Employee + Family
column: PPO
value: $412.50 per pay period
```

This prevents a number from being detached from its plan, coverage tier, network, or employee population.

## 2. Build Benefit Inventories

Raw text becomes structured HR and benefits facts:

```text
Medical
  ├─ Plan: PPO
  ├─ Coverage tier: Employee + Family
  ├─ Premium: $412.50 / pay period
  ├─ Deductible: $2,000
  └─ Out-of-pocket maximum: $6,000
```

The inventory recognizes broker-relevant elements such as:

- Coverage, exclusions, and limitations
- Premiums, deductibles, copays, and coinsurance
- Employer HSA/HRA funding
- Eligibility and enrollment rules
- Carriers, administrators, and networks
- Benefit limits, dates, and percentages
- Employee classes and coverage tiers
- Footnotes and qualifiers

Values are normalized for comparison—for example, `$2,250` becomes `2250 USD`—while original text remains available as evidence.

## 3. Align Old and New Provisions

The harness does not assume the same page or heading exists in both years. It matches sections using:

- Normalized heading similarity
- Benefit-category agreement
- Plan, carrier, and vendor overlap
- Fact-label and table-header overlap
- Neighboring-section context

Each section receives exactly one disposition:

```text
matched | ambiguous | old_only | new_only
```

An ambiguous match is retained for investigation instead of being forced. An `old_only` or `new_only` section becomes a possible removal or addition, with a recorded search of the opposite document.

## 4. Produce Deterministic Change Candidates

Within aligned sections, scripts compare normalized facts and emit typed candidates:

```text
numeric_changed
text_changed
qualifier_changed
entity_changed
added
removed
```

Example:

```yaml
finding_id: C-104
category: employee_cost
change: premium increased
old_value: $385.00 per pay period
new_value: $412.50 per pay period
old_evidence: old-p10-table2-r4-c3
new_evidence: new-p12-table2-r4-c3
```

This stage finds changes but does not let the model decide what evidence exists.

## 5. Assemble Bounded Model Packets

A packet normally covers one aligned top-level benefit section:

```text
┌──────────────────────────────────────┐
│ Packet: medical-ppo-001              │
├──────────────────────────────────────┤
│ Old/new section metadata             │
│ Structured old facts and tables      │
│ Structured new facts and tables      │
│ Deterministic candidate checklist    │
│ Evidence dictionary                  │
│ Addition/removal search records      │
│ Relevant broker-materiality rules    │
│ Required response JSON Schema        │
│ Coverage counters and packet ID      │
└──────────────────────────────────────┘
```

Packets are sorted deterministically by benefit category, source pages, alignment ID, and candidate ID.

If a section is too large, it is split only at safe boundaries:

- Between subsections
- Between complete table-row groups

A table row is never separated from its headers, plan and tier dimensions, or footnotes. The design test ceiling is 40,000 serialized characters per packet.

## 6. What Gemini Is Asked to Do

Through Agy, Gemini receives only the bounded packet and must:

1. Review the proposed alignment.
2. Account for every deterministic candidate.
3. Identify substantive changes the deterministic rules may have missed.
4. Assign benefit category and materiality.
5. Explain potential broker impact.
6. Cite only supplied evidence IDs.
7. Return strict schema-valid JSON.

Gemini cannot silently remove a deterministic candidate. If it overlooks or disputes one, the candidate remains in the results for verification.

## 7. Verify the Model Response Locally

After the model responds, local code verifies:

- Every cited evidence ID exists.
- Old and new values match their cited excerpts or cells.
- Table findings retain plan, tier, network, salary-band, and population context.
- Additions and removals include both positive evidence and an opposite-document search record.
- Every source section, deterministic candidate, and model packet is accounted for.

A failed or missing packet makes the run `incomplete`; it can never become “no material changes.”

## Responsibility Boundary

| Deterministic local harness | Gemini through Agy |
|---|---|
| Extract evidence exhaustively | Interpret bounded semantic context |
| Preserve pages and table dimensions | Review ambiguous alignment |
| Align and diff normalized facts | Find possibly missed substantive changes |
| Retain every candidate | Classify materiality and broker impact |
| Verify citations and coverage | Return evidence-linked structured JSON |
| Decide run completeness | Cannot declare processing complete |

The model acts as a constrained reviewer. The local evidence pipeline remains authoritative for completeness, provenance, and final run status.

## Related Design Documents

- [Benefits booklet comparison harness design](superpowers/specs/2026-08-15-benefits-booklet-comparison-harness-design.md)
- [Agy-only LLM call migration plan](superpowers/plans/2026-08-15-antigravity-cli-provider.md)
