from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

import pdfplumber
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from benefits_compare.contracts import (
    BBox,
    DocumentArtifact,
    ExtractionStatus,
    PageArtifact,
    TableArtifact,
    TextBlock,
)

LINE_VERTICAL_TOLERANCE = 3.0
PRINTED_PAGE_PATTERN = re.compile(r"^Printed Page (?P<page>\S+)$")


class IngestError(RuntimeError):
    pass


def extract_pdf(path: Path) -> DocumentArtifact:
    _validate_pdf(path)
    digest = sha256_file(path)
    image_only_pages = _read_image_only_flags(path)

    with pdfplumber.open(path) as pdf:
        pages = tuple(
            _extract_page(page, digest, index + 1, image_only_pages[index])
            for index, page in enumerate(pdf.pages)
        )

    complete = all(page.extraction_status is not ExtractionStatus.IMAGE_ONLY for page in pages)
    return DocumentArtifact(
        source_path=str(path),
        source_filename=path.name,
        source_sha256=digest,
        page_count=len(pages),
        pages=pages,
        complete=complete,
    )


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(8192), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_pdf(path: Path) -> None:
    try:
        reader = PdfReader(str(path))
    except (PdfReadError, ValueError, OSError) as exc:
        raise IngestError(f"corrupt pdf: {path}") from exc

    if reader.is_encrypted:
        raise IngestError(f"encrypted pdf: {path}")

    try:
        _ = len(reader.pages)
    except (PdfReadError, ValueError) as exc:
        raise IngestError(f"corrupt pdf: {path}") from exc


def _read_image_only_flags(path: Path) -> tuple[bool, ...]:
    try:
        reader = PdfReader(str(path))
    except (PdfReadError, ValueError, OSError) as exc:
        raise IngestError(f"corrupt pdf: {path}") from exc

    return tuple(_page_has_images(page) for page in reader.pages)


def _page_has_images(page: Any) -> bool:
    try:
        return len(page.images) > 0
    except (AttributeError, TypeError):
        return False


def _extract_page(
    page: pdfplumber.page.Page,
    digest: str,
    pdf_page: int,
    has_images: bool,
) -> PageArtifact:
    words = page.extract_words(
        extra_attrs=["fontname", "size"],
        keep_blank_chars=False,
        use_text_flow=True,
    )
    blocks = _group_words_into_blocks(words, digest, pdf_page)
    tables = _extract_tables(page, digest, pdf_page)

    warnings: list[str] = []
    if has_images and not blocks and not tables:
        extraction_status = ExtractionStatus.IMAGE_ONLY
    elif not blocks and not tables:
        extraction_status = ExtractionStatus.PARTIAL
        warnings.append("empty page")
    elif has_images:
        extraction_status = ExtractionStatus.PARTIAL
    else:
        extraction_status = ExtractionStatus.TEXT

    return PageArtifact(
        pdf_page=pdf_page,
        printed_page=_detect_printed_page(blocks),
        blocks=blocks,
        tables=tables,
        extraction_status=extraction_status,
        warnings=tuple(warnings),
    )


def _group_words_into_blocks(
    words: list[dict[str, Any]],
    digest: str,
    pdf_page: int,
) -> tuple[TextBlock, ...]:
    if not words:
        return ()

    ordered_words = sorted(words, key=lambda word: (float(word["top"]), float(word["x0"])))
    groups: list[list[dict[str, Any]]] = []
    current_group: list[dict[str, Any]] = []
    current_top: float | None = None

    for word in ordered_words:
        word_top = float(word["top"])
        if current_top is None or abs(word_top - current_top) <= LINE_VERTICAL_TOLERANCE:
            current_group.append(word)
            if current_top is None:
                current_top = word_top
            continue
        groups.append(current_group)
        current_group = [word]
        current_top = word_top

    if current_group:
        groups.append(current_group)

    blocks: list[TextBlock] = []
    for index, group in enumerate(groups):
        sorted_group = sorted(group, key=lambda word: float(word["x0"]))
        text = " ".join(str(word["text"]) for word in sorted_group).strip()
        if not text:
            continue
        blocks.append(
            TextBlock(
                block_id=_stable_object_id(digest, pdf_page, "block", index),
                pdf_page=pdf_page,
                bbox=_bbox_from_words(sorted_group),
                text=text,
                font_size=_as_float(sorted_group[0].get("size")),
                font_name=_as_str(sorted_group[0].get("fontname")),
            )
        )

    return tuple(blocks)


def _extract_tables(
    page: pdfplumber.page.Page,
    digest: str,
    pdf_page: int,
) -> tuple[TableArtifact, ...]:
    tables: list[TableArtifact] = []
    for index, table in enumerate(page.find_tables()):
        rows = table.extract()
        normalized_rows = tuple(
            tuple("" if cell is None else str(cell) for cell in row)
            for row in rows
            if row is not None
        )
        if not normalized_rows:
            continue
        bbox = tuple(float(value) for value in table.bbox)
        tables.append(
            TableArtifact(
                table_id=_stable_object_id(digest, pdf_page, "table", index),
                pdf_page=pdf_page,
                bbox=bbox,  # type: ignore[arg-type]
                rows=normalized_rows,
            )
        )
    return tuple(tables)


def _detect_printed_page(blocks: tuple[TextBlock, ...]) -> str | None:
    for block in blocks:
        match = PRINTED_PAGE_PATTERN.match(block.text)
        if match:
            return match.group("page")
    return None


def _stable_object_id(digest: str, pdf_page: int, kind: str, index: int) -> str:
    return f"{digest}:p{pdf_page}:{kind}:{index}"


def _bbox_from_words(words: list[dict[str, Any]]) -> BBox:
    x0 = min(float(word["x0"]) for word in words)
    top = min(float(word["top"]) for word in words)
    x1 = max(float(word["x1"]) for word in words)
    bottom = max(float(word["bottom"]) for word in words)
    return (x0, top, x1, bottom)


def _as_float(value: Any) -> float | None:
    if value is None:
        return None
    return float(value)


def _as_str(value: Any) -> str | None:
    if value is None:
        return None
    return str(value)
