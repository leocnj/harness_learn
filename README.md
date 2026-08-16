# Benefits booklet comparison harness

This repository provides a bounded, evidence-first comparison of two benefits
booklet PDFs for internal broker review. The generated material is not
client-ready and does not replace governing plan documents.

## Setup and model sign-in

Install the pinned environment:

```sh
uv sync
```

Check that the Antigravity CLI is installed:

```sh
agy --version
```

Start an interactive `agy` session and authenticate with your Google account.
Then run `agy models` to confirm that `Gemini 3.5 Flash (High)` is available.
The harness itself keeps the logical model identifier `gemini-3.5-flash`; it
maps that identifier to the configured Antigravity model.

Antigravity is the default provider. To use a legacy Gemini CLI installation,
set `BENEFITS_COMPARE_PROVIDER=gemini-cli`. The Antigravity executable and
display model can be overridden with `BENEFITS_COMPARE_AGY_BIN` and
`BENEFITS_COMPARE_AGY_MODEL`.

The legacy provider's `gemini --version` and `/stats model` checks are retained
only for operators maintaining an explicitly configured legacy installation.
The retired legacy “Sign in with Google” flow is not a supported consumer
authentication path; use the authenticated `agy` installation above.

Google sign-in is an operator setup step, not authorization to process employer
data. A personal Mac and personal AI Pro account do not by themselves approve
nonpublic employer documents. Obtain employer approval before selecting
`approved-internal` for those PDFs.

## Run a comparison

Use an explicit classification and the pinned model:

```sh
uv run benefits-compare \
  --old /path/to/old-booklet.pdf \
  --new /path/to/new-booklet.pdf \
  --output /path/to/comparison-run \
  --data-classification approved-internal \
  --model gemini-3.5-flash
```

Use `public` only for genuinely public inputs. `approved-internal` is an
operator assertion that the employer has approved the nonpublic processing
boundary; it does not make an unapproved document safe. Keep credentials and
model prompts out of commands, logs, tickets, and review prose.

Assessment packet size is controlled by `BENEFITS_COMPARE_MAX_PACKET_CHARS`,
which defaults to `40000`. Indivisible packets over the limit are skipped and
the run is marked `incomplete`; skipped packets are never treated as no-change
evidence. For a bounded exploratory run, set the variable explicitly, for
example `BENEFITS_COMPARE_MAX_PACKET_CHARS=60000`.

## Status and review semantics

Read `run.json` first. It is the run-level source for status, stage failures,
warnings, coverage, and model statistics.

- `complete`: the required stages and verification completed. A zero-finding
  result may be a valid no-change comparison when coverage is complete.
- `complete_with_warnings`: the comparison completed, but warnings require
  operator review before disposition.
- `incomplete`: required coverage or verification is missing. Do not convert
  missing pages, failed packets, absent candidates, or unresolved evidence
  into an absence, removal, or no-change claim.

Prioritize Critical and High findings. Check each finding against its cited PDF
pages and the corresponding evidence artifacts, including table row/column
context, affected population, qualifiers, and old/new values. A page warning,
partial extraction, conflicting evidence, or missing evidence is a reason to
pause and escalate—not a reason to infer that a benefit is absent.

Review `broker-review.md` and obtain broker confirmation for every finding and
disposition. The report is for internal broker review only; it is not
client-ready language.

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
  failures, and model statistics.
- `findings.json` — deterministic candidates, assessed/verified findings, and
  verification issues.
- `broker-review.md` — ordered internal review with evidence pages and broker
  disposition boxes.
- `evidence/` — page, table, evidence, alignment, and absence-search records.

If input approval or Gemini preflight fails, the requested output directory and
these artifacts are not created. Only safe recovery snapshots may remain in a
run-specific temporary location.
