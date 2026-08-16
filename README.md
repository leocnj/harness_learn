# Benefits booklet comparison harness

This repository provides a bounded, evidence-first comparison of two benefits
booklet PDFs for internal broker review. Generated material is not client-ready
and does not replace governing plan documents.

## Setup and OpenRouter boundary

Install the pinned environment:

```sh
uv sync
```

Create local configuration from the committed template:

```sh
cp .env.example .env
```

Set both values in the repository-root `.env` file. The file is gitignored and
the key is never printed, logged, or included in artifacts:

```dotenv
OPENROUTER_API_KEY=your-local-key
BENEFITS_COMPARE_OPENROUTER_MODEL=provider/model
```

OpenRouter is an external-processing boundary. Use `public` only for genuinely
public inputs. Use `approved-internal` only when the employer has approved
processing the nonpublic booklet documents. A personal Mac or personal AI
subscription does not provide employer approval. Before a live run, verify the
selected model's current chat-completions, JSON-schema, pricing, routing, and
retention terms on its official model page.

The harness does not perform a paid-credit guarantee during local preflight.
Preflight is local-only; a live request can still be rejected for authorization,
credit, rate-limit, model-capability, or provider reasons. There is no default
model, provider routing, or silent fallback.

## Run a comparison

Use an explicit classification. The model is read from `.env`; an optional
`--model` must exactly match `BENEFITS_COMPARE_OPENROUTER_MODEL`:

```sh
uv run benefits-compare \
  --old /path/to/old-booklet.pdf \
  --new /path/to/new-booklet.pdf \
  --output /path/to/comparison-run \
  --data-classification approved-internal
```

Assessment packet size is controlled by
`BENEFITS_COMPARE_MAX_PACKET_CHARS`, which defaults to `40000`. Indivisible
packets over the limit are skipped and the run is marked `incomplete`; skipped
packets are never treated as no-change evidence. For a bounded exploratory run,
set the variable explicitly, for example
`BENEFITS_COMPARE_MAX_PACKET_CHARS=60000`.

Evidence-only absence-search packets use the smaller
`BENEFITS_COMPARE_MAX_ABSENCE_PACKET_CHARS` bound, which defaults to `24000`.
Transient OpenRouter failures are retried up to two total attempts by default;
override this with `BENEFITS_COMPARE_OPENROUTER_ATTEMPTS` from `1` through `3`.

Only bounded assessment-packet JSON, the fixed review instruction, and the
response schema are sent to OpenRouter. Source PDFs, filesystem paths,
credentials, full prompts, and raw provider responses are not sent or stored as
runtime artifacts.

## Status and review semantics

Read `run.json` first. It is the run-level source for status, stage failures,
warnings, coverage, and safe model statistics.

- **complete**: required stages and verification completed. A zero-finding
  result may be a valid no-change comparison only when coverage is complete.
- **complete_with_warnings**: comparison completed, but warnings require
  operator review before disposition.
- **incomplete**: required coverage or verification is missing. Do not convert
  missing pages, failed packets, absent candidates, or unresolved evidence into
  an absence, removal, or no-change claim.

Prioritize Critical and High findings. Check each finding against its cited PDF
pages and corresponding evidence artifacts, including table row/column context,
affected population, qualifiers, and old/new values. A page warning, partial
extraction, conflicting evidence, or missing evidence is a reason to pause and
escalate—not a reason to infer that a benefit is absent.

Review `broker-review.md` and obtain broker confirmation for every finding and
disposition. The report is for internal broker review only; it is not client-
ready language.

## Exit codes

- **Exit 0** — complete comparison and artifacts written.
- **Exit 1** — complete with warnings; artifacts written, warnings require review.
- **Exit 2** — usage or preflight rejection, including missing classification,
  input approval failure, or model/preflight rejection.
- **Exit 3** — incomplete comparison or an artifact/reporting failure after
  preflight.

## Artifacts

Successful runs write these paths below the requested output directory:

- `run.json` — status-first audit metadata, stage records, coverage, warnings,
  failures, and safe model statistics.
- `findings.json` — deterministic candidates, assessed/verified findings, and
  verification issues.
- `broker-review.md` — ordered internal review with evidence pages and broker
  disposition boxes.
- `evidence/` — page, table, evidence, alignment, and absence-search records.

If input approval or OpenRouter preflight fails, the requested output directory
and these artifacts are not created. Only safe recovery snapshots may remain in
a run-specific temporary location.
