# Benefits booklet comparison operator skill

Use this workflow for an internal, evidence-first comparison of two benefits
booklet PDFs. It is an operator guide, not a replacement for the pipeline,
verification contracts, or governing plan documents.

## Before running

- Confirm that the old and new PDFs are the intended pair and that their use is
  approved for the selected data classification.
- Use `public` only for public documents. Use `approved-internal` only when the
  employer has approved processing the nonpublic booklet documents. A personal
  Mac or personal subscription is not employer approval.
- Copy `.env.example` to `.env`, then set `OPENROUTER_API_KEY` and
  `BENEFITS_COMPARE_OPENROUTER_MODEL` locally. Never put the key in shell
  history, tickets, or client communications.
- Verify the selected model's current OpenRouter chat-completions,
  JSON-schema, pricing, routing, and retention terms before the first live
  request. Local preflight does not guarantee credits or request acceptance.

## Exact bounded command

```sh
uv run benefits-compare \
  --old /path/to/old-booklet.pdf \
  --new /path/to/new-booklet.pdf \
  --output /path/to/comparison-run \
  --data-classification approved-internal
```

The command requires both input paths, an output directory, and an explicit
classification. If `--model` is supplied, it must exactly match
`BENEFITS_COMPARE_OPENROUTER_MODEL` from `.env`. There is no model default or
silent provider fallback.

Large evidence-only absence-search packets use a separate default bound of
`24000` characters via `BENEFITS_COMPARE_MAX_ABSENCE_PACKET_CHARS`. Transient
OpenRouter failures are retried up to two total attempts by default; this can
be bounded from `1` through `3` with
`BENEFITS_COMPARE_OPENROUTER_ATTEMPTS`.

Only already-bounded assessment-packet JSON, the fixed review instruction, and
the response schema cross the OpenRouter boundary. Source PDFs, local paths,
credentials, full prompts, and raw provider responses do not enter runtime
artifacts.

## Review order

1. Open `run.json` first. Check `run_status`, stage failures, warnings, model
   statistics, and coverage before opening findings.
2. Treat `complete_with_warnings` as requiring review of every warning. Treat
   `incomplete` as a failed comparison for decision-making: do not call a
   missing section, missing candidate, missing page, or failed packet an
   absence or a no-change result.
3. Prioritize `Critical` and `High` findings. Then review Medium and Low
   findings and any unresolved warning or coverage issue.
4. Open the relevant files under `evidence/` and use the cited PDF page
  evidence to check old and new values, table context, population, and
  qualifiers. investigate partial and conflicting evidence; partial,
   conflicting, missing, empty, image-only, or otherwise incomplete page
   evidence must remain unresolved until a reviewer obtains adequate support.
5. Review `broker-review.md`, then require broker confirmation for each finding
   before disposition. The generated review is internal and **not client-ready**;
   it must not be presented as a client communication or as a substitute for
   broker or governing-plan review.

Never reinterpret incomplete coverage as absence, removal, or no change. No
verified evidence and no complete coverage is not evidence that a benefit was
removed. Escalate unresolved evidence, warnings, and governing-document
conflicts to the broker.
