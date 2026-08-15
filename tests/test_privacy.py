from __future__ import annotations

from pathlib import Path

import pytest
from pypdf.errors import ParseError
from reportlab.pdfgen import canvas

from benefits_compare import privacy
from benefits_compare.contracts import DataClassification
from benefits_compare.privacy import inspect_inputs


def write_text_pdf(path: Path, text: str) -> None:
    pdf = canvas.Canvas(str(path))
    pdf.drawString(72, 720, text)
    pdf.save()


def write_minimal_pdfs(tmp_path: Path) -> tuple[Path, Path]:
    old = tmp_path / "old.pdf"
    new = tmp_path / "new.pdf"
    write_text_pdf(old, "2026 public plan summary old version")
    write_text_pdf(new, "2027 public plan summary new version")
    return old, new


def write_text_pdfs(tmp_path: Path, old_text: str, new_text: str) -> tuple[Path, Path]:
    old = tmp_path / "old.pdf"
    new = tmp_path / "new.pdf"
    write_text_pdf(old, old_text)
    write_text_pdf(new, new_text)
    return old, new


def test_explicit_public_pair_is_approved(tmp_path: Path) -> None:
    old, new = write_minimal_pdfs(tmp_path)

    result = inspect_inputs(old, new, DataClassification.PUBLIC)

    assert result.approved is True
    assert result.classification is DataClassification.PUBLIC
    assert result.input_hashes.keys() == {"old", "new"}
    assert result.blocking_reasons == ()


def test_duplicate_hashes_are_rejected(tmp_path: Path) -> None:
    old = tmp_path / "old.pdf"
    new = tmp_path / "new.pdf"
    write_text_pdf(old, "same public summary")
    new.write_bytes(old.read_bytes())

    result = inspect_inputs(old, new, DataClassification.PUBLIC)

    assert result.approved is False
    assert "distinct file contents" in " ".join(result.blocking_reasons)


def test_same_path_is_rejected(tmp_path: Path) -> None:
    old, _ = write_minimal_pdfs(tmp_path)

    result = inspect_inputs(old, old, DataClassification.PUBLIC)

    assert result.approved is False
    assert "distinct files" in " ".join(result.blocking_reasons)


def test_non_pdf_signature_is_rejected(tmp_path: Path) -> None:
    old = tmp_path / "old.pdf"
    new = tmp_path / "new.pdf"
    old.write_bytes(b"not-a-pdf")
    new.write_bytes(b"%PDF-1.7\n%valid-enough-header")

    result = inspect_inputs(old, new, DataClassification.PUBLIC)

    assert result.approved is False
    assert "valid PDF signature" in " ".join(result.blocking_reasons)


def test_malformed_signed_pdf_is_rejected_cleanly(tmp_path: Path) -> None:
    old = tmp_path / "old.pdf"
    new = tmp_path / "new.pdf"
    old.write_bytes(b"%PDF-1.7\nthis is not a real pdf body")
    write_text_pdf(new, "public plan summary")

    result = inspect_inputs(old, new, DataClassification.PUBLIC)

    assert result.approved is False
    assert "old input must be a readable PDF" in result.blocking_reasons
    joined_reasons = " ".join(result.blocking_reasons)
    assert "this is not a real pdf body" not in joined_reasons


def test_pypdf_parser_error_is_rejected_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old, new = write_minimal_pdfs(tmp_path)

    def raise_parser_error(_path: Path) -> str:
        raise ParseError("parser detail must not escape")

    monkeypatch.setattr(privacy, "_extract_text", raise_parser_error)

    result = inspect_inputs(old, new, DataClassification.PUBLIC)

    assert result.approved is False
    assert result.blocking_reasons == (
        "old input must be a readable PDF",
        "new input must be a readable PDF",
    )
    assert "parser detail must not escape" not in " ".join(result.blocking_reasons)


@pytest.mark.parametrize(
    "text",
    [
        "SSN 123-45-6789",
        "Patient: Jane Example Date of Birth: 01/02/1980",
        "Member ID: ABC123456 Claim diagnosis: diabetes",
    ],
)
def test_high_risk_member_data_is_rejected(tmp_path: Path, text: str) -> None:
    old, new = write_text_pdfs(tmp_path, text, "public plan summary")

    result = inspect_inputs(old, new, DataClassification.APPROVED_INTERNAL)

    assert result.approved is False
    assert result.blocking_reasons
    joined_reasons = " ".join(result.blocking_reasons)
    assert "123-45-6789" not in joined_reasons
    assert "Jane Example" not in joined_reasons
    assert "ABC123456" not in joined_reasons
