from __future__ import annotations

from base64 import b64decode
from io import BytesIO
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from reportlab.lib.colors import black, lightgrey
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from reportlab.platypus import Table, TableStyle

ONE_BY_ONE_PNG = b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR4nGNgYAAAAAMAASsJTYQAAAAASUVORK5CYII="
)


def build_table_pdf(tmp_path: Path) -> Path:
    pdf_path = tmp_path / "table.pdf"
    doc = canvas.Canvas(str(pdf_path), pagesize=letter)
    doc.setFont("Helvetica-Bold", 14)
    doc.drawString(72, 740, "Medical Deductible")

    table = Table(
        [
            ("Plan", "In-Network", "Out-of-Network"),
            ("Employee Only", "$500", "$1,000"),
            ("Family", "$1,000", "$2,000"),
        ],
        colWidths=(150, 150, 150),
        rowHeights=(24, 24, 24),
    )
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), lightgrey),
                ("GRID", (0, 0), (-1, -1), 1, black),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ]
        )
    )
    table.wrapOn(doc, *letter)
    table.drawOn(doc, 72, 620)
    doc.save()
    return pdf_path


def build_two_page_text_pdf(tmp_path: Path) -> Path:
    pdf_path = tmp_path / "two-page-text.pdf"
    doc = canvas.Canvas(str(pdf_path), pagesize=letter)
    for page_number, sentence in (
        (1, "Benefits Overview includes medical, dental, and vision coverage."),
        (2, "Benefits Overview includes flexible spending and life insurance."),
    ):
        doc.setFont("Helvetica-Bold", 14)
        doc.drawString(72, 740, "Benefits Overview")
        doc.setFont("Helvetica", 11)
        doc.drawString(72, 710, f"Printed Page {page_number}")
        doc.drawString(72, 690, sentence)
        doc.showPage()
    doc.save()
    return pdf_path


def build_image_only_pdf(tmp_path: Path) -> Path:
    pdf_path = tmp_path / "image-only.pdf"
    png_path = tmp_path / "image-only-source.png"
    png_path.write_bytes(ONE_BY_ONE_PNG)

    doc = canvas.Canvas(str(pdf_path), pagesize=letter)
    doc.drawImage(ImageReader(BytesIO(png_path.read_bytes())), 72, 540, width=220, height=180)
    doc.save()
    return pdf_path


def build_mixed_content_pdf(tmp_path: Path) -> Path:
    pdf_path = tmp_path / "mixed-content.pdf"
    png_path = tmp_path / "mixed-content-source.png"
    png_path.write_bytes(ONE_BY_ONE_PNG)

    doc = canvas.Canvas(str(pdf_path), pagesize=letter)
    doc.setFont("Helvetica-Bold", 14)
    doc.drawString(72, 740, "Benefits Snapshot")
    doc.setFont("Helvetica", 11)
    doc.drawString(72, 710, "Printed Page 3")
    doc.drawImage(ImageReader(BytesIO(png_path.read_bytes())), 72, 520, width=180, height=120)
    doc.save()
    return pdf_path


def build_encrypted_pdf(tmp_path: Path) -> Path:
    source_pdf = build_two_page_text_pdf(tmp_path)
    encrypted_pdf = tmp_path / "encrypted.pdf"
    writer = PdfWriter()
    reader = PdfReader(str(source_pdf))
    for page in reader.pages:
        writer.add_page(page)
    writer.encrypt("benefits")
    with encrypted_pdf.open("wb") as handle:
        writer.write(handle)
    return encrypted_pdf


def build_corrupt_pdf(tmp_path: Path) -> Path:
    pdf_path = tmp_path / "corrupt.pdf"
    pdf_path.write_bytes(b"%PDF-1.7\nnot-a-real-pdf\n")
    return pdf_path


def build_empty_pdf(tmp_path: Path) -> Path:
    pdf_path = tmp_path / "empty.pdf"
    doc = canvas.Canvas(str(pdf_path), pagesize=letter)
    doc.showPage()
    doc.save()
    return pdf_path


def build_merged_heading_table_pdf(tmp_path: Path) -> Path:
    pdf_path = tmp_path / "merged-heading-table.pdf"
    doc = canvas.Canvas(str(pdf_path), pagesize=letter)
    table = Table(
        [
            ("Medical Plan", "", ""),
            ("Coverage Tier", "In-Network", "Out-of-Network"),
            ("Employee Only", "$500", "$1,000"),
            ("Family", "$1,000", "$2,000"),
        ],
        colWidths=(150, 150, 150),
        rowHeights=(24, 24, 24, 24),
    )
    table.setStyle(
        TableStyle(
            [
                ("SPAN", (0, 0), (-1, 0)),
                ("BACKGROUND", (0, 1), (-1, 1), lightgrey),
                ("GRID", (0, 0), (-1, -1), 1, black),
                ("FONTNAME", (0, 0), (-1, 1), "Helvetica-Bold"),
            ]
        )
    )
    table.wrapOn(doc, *letter)
    table.drawOn(doc, 72, 596)
    doc.save()
    return pdf_path
