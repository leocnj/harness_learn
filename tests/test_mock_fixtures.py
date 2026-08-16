from __future__ import annotations

import json
from pathlib import Path

from pypdf import PdfReader

from benefits_compare.ingest import extract_pdf, sha256_file

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = REPO_ROOT / "tests" / "fixtures"
MANIFEST = FIXTURES / "mock_benefits_pages.json"


def test_committed_mock_pdfs_have_locked_page_counts_and_content() -> None:
    old = FIXTURES / "mock_old.pdf"
    new = FIXTURES / "mock_new.pdf"

    assert PdfReader(str(old)).get_num_pages() == 3
    assert PdfReader(str(new)).get_num_pages() == 3
    assert "$3,300" in "\n".join(block.text for block in extract_pdf(old).pages[0].blocks)
    assert "$3,400" in "\n".join(block.text for block in extract_pdf(new).pages[0].blocks)
    assert "$235" in "\n".join(block.text for block in extract_pdf(old).pages[1].blocks)
    assert "$238" in "\n".join(block.text for block in extract_pdf(new).pages[1].blocks)
    assert "$3,800" in "\n".join(block.text for block in extract_pdf(old).pages[2].blocks)
    assert "$3,900" in "\n".join(block.text for block in extract_pdf(new).pages[2].blocks)


def test_manifest_preserves_original_page_provenance() -> None:
    manifest = json.loads(MANIFEST.read_text())
    old = FIXTURES / "mock_old.pdf"
    new = FIXTURES / "mock_new.pdf"

    assert manifest["schema_version"] == 1
    assert manifest["fixture_page_map"]["old"] == [4, 18, 19]
    assert manifest["fixture_page_map"]["new"] == [4, 20, 21]
    assert manifest["fixture_documents"]["old"]["page_count"] == 3
    assert manifest["fixture_documents"]["new"]["page_count"] == 3
    assert manifest["fixture_documents"]["old"]["sha256"] == sha256_file(old)
    assert manifest["fixture_documents"]["new"]["sha256"] == sha256_file(new)
