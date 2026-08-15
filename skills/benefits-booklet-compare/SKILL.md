# Benefits booklet comparison operator skill

Use this workflow for an internal, evidence-first comparison of two benefits
booklet PDFs. It is an operator guide, not a replacement for the pipeline,
verification contracts, or governing plan documents.

## Before running

- Confirm that the old and new PDFs are the intended pair and that their use is
  approved for the selected data classification.
- Use `public` only for public documents. Use `approved-internal` only when the
  employer has approved processing the nonpublic booklet documents. A personal
  Mac or personal AI Pro account is not employer approval.
- Do not put credentials, prompts, or model output into shell history,
  tickets, or client communications.
- Use the pinned model exactly: `gemini-3.5-flash`. Do not substitute `pro`,
  `auto`, or another model identifier.
- Complete the interactive Google setup by selecting **Sign in with Google**,
  then inspect `/stats model` before using the harness.

## Exact bounded command

```sh
uv run benefits-compare \
  --old /path/to/old-booklet.pdf \
  --new /path/to/new-booklet.pdf \
  --output /path/to/comparison-run \
  --data-classification approved-internal \
  --model gemini-3.5-flash
```

Choose `--data-classification public` for genuinely public PDFs. The command
requires both input paths, an output directory, an explicit classification,
and the pinned model.

## Review order

1. Open `run.json` first. Check `run_status`, stage failures, warnings, model
   stats, and coverage before opening findings.
2. Treat `complete_with_warnings` as requiring review of every warning. Treat
   `incomplete` as a failed comparison for decision-making: do not call a
   missing section, missing candidate, missing page, or failed packet an
   absence or a no-change result.
3. Prioritize `Critical` and `High` findings. Then review Medium and Low
   findings and any unresolved warning or coverage issue.
4. Open the relevant files under `evidence/` and use the cited PDF page
   evidence to check the old and new values, table context, population, and
   qualifiers. The operator must investigate partial and conflicting evidence;
   partial,
   conflicting, missing, empty, image-only, or otherwise incomplete page
   evidence must remain unresolved until a reviewer obtains adequate source
   support.
5. Review `broker-review.md`, then require broker confirmation for each finding
   before disposition. The generated review is internal and **not client-ready**;
   it must not be presented as a client communication or as a substitute for
   broker or governing-plan review.

Never reinterpret incomplete coverage as absence, removal, or no change. No
verified evidence and no complete coverage is not evidence that a benefit was
removed. Escalate unresolved evidence, warnings, and governing-document
conflicts to the broker.
