# Old National 2025–2026 provisional gold set

`gold.json` is a machine-assisted, provisional set of independently observed
anchors between the 2025 and 2026 new-hire benefits booklets. It is intended
for offline acceptance checks of the comparison harness, not as business
ground truth. An insurance SME must change the top-level `review_status` from
`provisional_machine_assisted` to `sme_reviewed` before using the set for a
business decision.

Each anchor records its category, materiality, old and new value, affected
population, and the old/new PDF pages that should support it. Added items also
require a document-wide absence search in the old booklet. The deductible
footnote anchor is a low-materiality negative control: changed footnote numbers
do not by themselves represent a substantive benefit change.

The benchmark scorer in `tests/test_benchmark.py` matches each assessed finding
to at most one anchor using normalized category, exact normalized old/new value
signatures, affected-population compatibility, and overlap with the expected
old/new evidence pages. Missing anchors count against recall. Findings that do
not match an anchor are reported as review burden (`extras`); they do not make
recall look better. Unsupported critical/high findings are counted separately.

Offline sample checks compute the PDF SHA-256 values at test time and compare
them with the hashes returned by ingestion. Hashes are intentionally not
hardcoded because the sample PDFs remain untracked local inputs. If either
sample is absent, the extraction test reports an explicit pytest skip.

The default suite is offline and does not invoke Gemini:

```text
uv run pytest -m "not live_gemini" tests/test_benchmark.py
```

The live acceptance test is opt-in only and was not run for Task 13:

```text
uv run pytest -m live_gemini tests/test_benchmark.py -v
```
