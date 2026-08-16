from __future__ import annotations

import argparse
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError

OLD_SOURCE_PAGES = (4, 18, 19)
NEW_SOURCE_PAGES = (4, 20, 21)
OLD_SOURCE_PAGE_COUNT = 38
NEW_SOURCE_PAGE_COUNT = 40
FIXTURE_PAGE_COUNT = 3


def _copy_pages(source: Path, pages: tuple[int, ...], output: Path) -> None:
    reader = _read_source(source)
    writer = PdfWriter()
    for page_number in pages:
        writer.add_page(reader.pages[page_number - 1])
    with output.open("wb") as handle:
        writer.write(handle)

    generated = PdfReader(str(output))
    if generated.is_encrypted or len(generated.pages) != FIXTURE_PAGE_COUNT:
        raise ValueError(f"generated fixture must be an unencrypted three-page PDF: {output}")


def _read_source(source: Path) -> PdfReader:
    if not source.is_file():
        raise ValueError(f"source PDF does not exist: {source}")
    try:
        reader = PdfReader(str(source))
    except (OSError, PdfReadError, ValueError) as exc:
        raise ValueError(f"source PDF is unreadable: {source}") from exc
    if reader.is_encrypted:
        raise ValueError(f"source PDF must not be encrypted: {source}")
    return reader


def _require_page_count(reader: PdfReader, source: Path, expected: int) -> None:
    if len(reader.pages) != expected:
        raise ValueError(f"{source} must contain exactly {expected} pages")


def build_mock_benefit_pdfs(
    old_source: Path,
    new_source: Path,
    destination: Path,
) -> tuple[Path, Path]:
    old_reader = _read_source(old_source)
    new_reader = _read_source(new_source)
    _require_page_count(old_reader, old_source, OLD_SOURCE_PAGE_COUNT)
    _require_page_count(new_reader, new_source, NEW_SOURCE_PAGE_COUNT)

    destination.mkdir(parents=True, exist_ok=True)
    old_output = destination / "mock_old.pdf"
    new_output = destination / "mock_new.pdf"
    _copy_pages(old_source, OLD_SOURCE_PAGES, old_output)
    _copy_pages(new_source, NEW_SOURCE_PAGES, new_output)
    return old_output, new_output


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--old-source", type=Path, required=True)
    parser.add_argument("--new-source", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    try:
        build_mock_benefit_pdfs(args.old_source, args.new_source, args.output_dir)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
