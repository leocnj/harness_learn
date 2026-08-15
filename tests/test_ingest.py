from __future__ import annotations

from pathlib import Path

import pytest

from benefits_compare.contracts import ExtractionStatus
from benefits_compare.ingest import IngestError, extract_pdf
from tests.fixtures.build_pdfs import (
    build_corrupt_pdf,
    build_empty_pdf,
    build_encrypted_pdf,
    build_image_only_pdf,
    build_merged_heading_table_pdf,
    build_table_pdf,
    build_two_page_text_pdf,
)


def test_extract_pdf_preserves_page_and_table_coordinates(tmp_path: Path) -> None:
    doc = extract_pdf(build_table_pdf(tmp_path))

    assert doc.page_count == 1
    assert doc.pages[0].pdf_page == 1
    assert doc.pages[0].tables[0].rows[1][1] == "$500"
    assert doc.pages[0].tables[0].bbox is not None


def test_image_only_page_is_incomplete(tmp_path: Path) -> None:
    doc = extract_pdf(build_image_only_pdf(tmp_path))

    assert doc.pages[0].extraction_status is ExtractionStatus.IMAGE_ONLY
    assert doc.complete is False


def test_extract_pdf_rejects_encrypted_input(tmp_path: Path) -> None:
    with pytest.raises(IngestError, match="encrypted"):
        extract_pdf(build_encrypted_pdf(tmp_path))


def test_extract_pdf_rejects_corrupt_input(tmp_path: Path) -> None:
    with pytest.raises(IngestError, match="corrupt"):
        extract_pdf(build_corrupt_pdf(tmp_path))


def test_empty_non_image_page_is_partial_with_warning(tmp_path: Path) -> None:
    doc = extract_pdf(build_empty_pdf(tmp_path))

    assert doc.pages[0].extraction_status is ExtractionStatus.PARTIAL
    assert doc.pages[0].warnings == ("empty page",)
    assert doc.complete is True


def test_extract_pdf_keeps_repeated_headers_on_each_page(tmp_path: Path) -> None:
    doc = extract_pdf(build_two_page_text_pdf(tmp_path))

    assert doc.page_count == 2
    for expected_page, page in enumerate(doc.pages, start=1):
        assert page.pdf_page == expected_page
        assert page.extraction_status is ExtractionStatus.TEXT
        assert any(block.text == "Benefits Overview" for block in page.blocks)


def test_extract_pdf_reads_table_with_merged_heading(tmp_path: Path) -> None:
    doc = extract_pdf(build_merged_heading_table_pdf(tmp_path))

    assert doc.pages[0].tables[0].rows[0][0] == "Medical Plan"
    assert doc.pages[0].tables[0].rows[2][1] == "$500"
