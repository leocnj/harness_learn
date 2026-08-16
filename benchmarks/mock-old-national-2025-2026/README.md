# Compact Old National 2025–2026 development benchmark

This benchmark uses only six committed development-fixture pages: source pages
4, 18, and 19 from the 2025 booklet, and source pages 4, 20, and 21 from the
2026 booklet. The fixtures are three pages each, so their local page numbers
are 1–3 and must not be confused with the original booklet page numbers.

`tests/fixtures/mock_benefits_pages.json` records the source-to-fixture page
mapping and SHA-256 identities. `gold.json` contains changes visible on those
six pages only. It intentionally does not claim that the compact fixture is a
complete representation of either full booklet.

The anchors are `provisional_machine_assisted` and support development
regression tests only. An insurance SME must review the set and change the
review status before any metric can be treated as business-quality recall.
The HSA company-contribution item is an explicit non-change negative control;
it is never part of the recall denominator.

Generate the fixtures from the local, ignored source PDFs with:

```text
uv run python tests/fixtures/build_mock_benefit_pdfs.py \
  --old-source data/old-national-2025-new-hire-benefits-guide.pdf \
  --new-source data/old-national-2026-new-hire-benefits-guide.pdf \
  --output-dir tests/fixtures
```

No source PDF is committed by this benchmark, and no live provider call is
required for its offline fixture tests.
