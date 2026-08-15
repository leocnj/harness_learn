# Old National 2025–2026 provisional gold set

`gold.json` is a machine-assisted, provisional set of independently observed
anchors between the 2025 and 2026 new-hire benefits booklets. It is intended
for offline acceptance checks of the comparison harness, not as business
ground truth. An insurance SME must change the top-level `review_status` from
`provisional_machine_assisted` to `sme_reviewed` before using the set for a
business decision.

Each anchor records its descriptive category, canonical taxonomy category,
materiality, old and new value, affected population, and the old/new PDF pages
that should support it. Added items also require a `PipelineResult` with a
structurally matching deterministic candidate, overlapping evidence, and an
`absence-search` detector source. Document-wide new-section additions require
`NEW_ONLY` alignment status and nonempty matching search terms. A matched
fact-level addition may have empty alignment search terms when its local
fact-diff evidence and candidate provenance match. The scorer does not accept
a model-only synthetic absence flag. The deductible
footnote anchor is a low-materiality negative control: changed footnote numbers
do not by themselves represent a substantive benefit change and are forbidden
from satisfying recall.

The benchmark scorer in `tests/test_benchmark.py` matches each assessed finding
to at most one anchor using the current taxonomy/category aliases, exact
normalized old/new value signatures, affected-population compatibility, and
overlap between contract evidence IDs and the expected old/new evidence pages.
For a `PipelineResult`, only `verification.findings` are scored; assessment
output rejected by verification cannot satisfy recall. Missing anchors count
against recall. Findings that do not match an anchor are reported as review
burden (`extras`); they do not make recall look better. Unsupported claims
rejected by verification are counted separately, and any matching negative
control is reported as a `negative_control_violation`. Scoring accepts only a
complete `PipelineResult` or complete `VerificationResult`; assessment
batches, raw finding tuples, and other model-output shapes produce explicit
gate-failed metrics rather than recall.

Low-severity packet warnings, including a recorded schema-repair attempt, do
not count as unsupported claims when the finding remains accepted and
verification is complete. Unsupported metrics use rejected findings and
support/conflict/missing-evidence verification failures. Direct scoring of an
incomplete `PipelineResult` or `VerificationResult` returns explicit
gate-failed metrics rather than valid recall. A verified finding population
may be narrower than the deterministic candidate population when all other
dimensions remain compatible; disjoint populations still reject.

Offline sample checks compute the PDF SHA-256 values at test time and compare
them with the hashes returned by ingestion. Hashes are intentionally not
hardcoded because the sample PDFs remain untracked local inputs. If either
sample is absent, the extraction test reports an explicit pytest skip.

The default suite is offline and does not invoke Gemini:

```text
uv run pytest -m "not live_gemini" tests/test_benchmark.py
```

The live acceptance test is opt-in only, requires exactly `run_status ==
complete` and `verification.complete == true`, and was not run for Task 13:

```text
uv run pytest -m live_gemini tests/test_benchmark.py -v
```
