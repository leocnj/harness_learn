from __future__ import annotations

import hashlib
import re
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
    build_mixed_content_pdf,
    build_table_pdf,
    build_two_page_text_pdf,
)


def test_extract_pdf_preserves_page_and_table_coordinates(tmp_path: Path) -> None:
    pdf = build_table_pdf(tmp_path)
    doc = extract_pdf(pdf)

    assert doc.page_count == 1
    assert doc.source_filename == "table.pdf"
    assert re.fullmatch(r"[0-9a-f]{64}", doc.source_sha256)
    assert doc.source_sha256 == hashlib.sha256(pdf.read_bytes()).hexdigest()
    assert doc.pages[0].pdf_page == 1
    assert doc.pages[0].blocks[0].text == "Medical Deductible"
    assert doc.pages[0].blocks[0].bbox == pytest.approx((72.0, 40.898, 198.812, 54.898), abs=0.001)
    assert doc.pages[0].tables[0].rows[1][1] == "$500"
    assert doc.pages[0].tables[0].bbox == pytest.approx((72.0, 100.0, 522.0, 172.0), abs=0.001)


def test_extract_pdf_ids_are_deterministic_across_repeated_extraction(tmp_path: Path) -> None:
    pdf = build_table_pdf(tmp_path)

    first = extract_pdf(pdf)
    second = extract_pdf(pdf)

    assert first.pages[0].blocks[0].block_id == f"{first.source_sha256}:p1:block:0"
    assert first.pages[0].tables[0].table_id == f"{first.source_sha256}:p1:table:0"
    assert tuple(block.block_id for block in first.pages[0].blocks) == tuple(
        block.block_id for block in second.pages[0].blocks
    )
    assert tuple(table.table_id for table in first.pages[0].tables) == tuple(
        table.table_id for table in second.pages[0].tables
    )


def test_image_only_page_is_incomplete(tmp_path: Path) -> None:
    doc = extract_pdf(build_image_only_pdf(tmp_path))

    assert doc.pages[0].extraction_status is ExtractionStatus.IMAGE_ONLY
    assert doc.complete is False


def test_mixed_content_page_stays_text_when_extraction_succeeds(tmp_path: Path) -> None:
    doc = extract_pdf(build_mixed_content_pdf(tmp_path))

    assert doc.pages[0].extraction_status is ExtractionStatus.TEXT
    assert doc.pages[0].printed_page == "3"
    assert doc.complete is True


def test_extract_pdf_rejects_encrypted_input(tmp_path: Path) -> None:
    with pytest.raises(IngestError, match="encrypted"):
        extract_pdf(build_encrypted_pdf(tmp_path))


def test_extract_pdf_rejects_corrupt_input(tmp_path: Path) -> None:
    with pytest.raises(IngestError, match="corrupt"):
        extract_pdf(build_corrupt_pdf(tmp_path))


def test_empty_non_image_page_is_empty_with_warning(tmp_path: Path) -> None:
    doc = extract_pdf(build_empty_pdf(tmp_path))

    assert doc.pages[0].extraction_status is ExtractionStatus.EMPTY
    assert doc.pages[0].warnings == ("empty page",)
    assert doc.complete is True


def test_extract_pdf_keeps_repeated_headers_on_each_page(tmp_path: Path) -> None:
    doc = extract_pdf(build_two_page_text_pdf(tmp_path))

    assert doc.page_count == 2
    for expected_page, page in enumerate(doc.pages, start=1):
        assert page.pdf_page == expected_page
        assert page.extraction_status is ExtractionStatus.TEXT
        assert page.printed_page == str(expected_page)
        assert any(block.text == "Benefits Overview" for block in page.blocks)
        assert any(block.text == f"Printed Page {expected_page}" for block in page.blocks)

    assert doc.pages[0].blocks[1].bbox == pytest.approx((72.0, 73.277, 144.765, 84.277), abs=0.001)
    assert doc.pages[1].blocks[1].bbox == pytest.approx((72.0, 73.277, 144.765, 84.277), abs=0.001)


def test_extract_pdf_reads_table_with_merged_heading(tmp_path: Path) -> None:
    doc = extract_pdf(build_merged_heading_table_pdf(tmp_path))

    assert doc.pages[0].tables[0].rows[0][0] == "Medical Plan"
    assert doc.pages[0].tables[0].rows[2][1] == "$500"
