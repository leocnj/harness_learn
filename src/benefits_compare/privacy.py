from __future__ import annotations

import hashlib
import re
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from benefits_compare.contracts import DataClassification, InputApproval

PDF_SIGNATURE = b"%PDF-"
SSN_PATTERN = re.compile(r"\bssn\b[\s:#-]*\d{3}-\d{2}-\d{4}\b", re.IGNORECASE)
PATIENT_PATTERN = re.compile(r"\bpatient\b", re.IGNORECASE)
DOB_PATTERN = re.compile(r"\b(date of birth|dob)\b[\s:#-]*\d{1,2}/\d{1,2}/\d{2,4}\b", re.IGNORECASE)
MEMBER_ID_PATTERN = re.compile(r"\bmember\s*(id|identifier)\b[\s:#-]*[a-z0-9-]+\b", re.IGNORECASE)
CLAIM_PATTERN = re.compile(r"\bclaim\b", re.IGNORECASE)


def inspect_inputs(old: Path, new: Path, classification: DataClassification) -> InputApproval:
    provided_paths = {"old": old, "new": new}
    reasons: list[str] = []
    resolved_paths: dict[str, Path] = {}

    for side, path in provided_paths.items():
        if path.suffix.lower() != ".pdf":
            reasons.append(f"{side} input must use a .pdf suffix")
            continue
        try:
            resolved_paths[side] = path.resolve(strict=True)
        except FileNotFoundError:
            reasons.append(f"{side} input must exist")

    if len(resolved_paths) == 2 and resolved_paths["old"] == resolved_paths["new"]:
        reasons.append("old and new inputs must be distinct files")

    valid_pdf_paths: dict[str, Path] = {}
    for side, path in resolved_paths.items():
        try:
            with path.open("rb") as handle:
                signature = handle.read(len(PDF_SIGNATURE))
        except OSError:
            reasons.append(f"{side} input must be readable")
            continue
        if signature != PDF_SIGNATURE:
            reasons.append(f"{side} input must begin with a valid PDF signature")
            continue
        valid_pdf_paths[side] = path

    hashes: dict[str, str] = {}
    if len(valid_pdf_paths) == 2:
        hashes = {side: _sha256_file(path) for side, path in valid_pdf_paths.items()}
        if hashes["old"] == hashes["new"]:
            reasons.append("old and new inputs must have distinct file contents")

    if len(valid_pdf_paths) == 2 and not reasons:
        reasons.extend(_scan_high_risk_content(valid_pdf_paths))

    return InputApproval(
        approved=not reasons,
        classification=classification,
        input_hashes=hashes,
        blocking_reasons=tuple(dict.fromkeys(reasons)),
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _scan_high_risk_content(paths: dict[str, Path]) -> list[str]:
    reasons: list[str] = []
    for side, path in paths.items():
        try:
            text = _extract_text(path)
        except (OSError, PdfReadError, ValueError):
            reasons.append(f"{side} input must be a readable PDF")
            continue
        if SSN_PATTERN.search(text):
            reasons.append(f"{side} input contains labeled SSN data")
        if PATIENT_PATTERN.search(text) and DOB_PATTERN.search(text):
            reasons.append(f"{side} input contains patient identity with date-of-birth data")
        if MEMBER_ID_PATTERN.search(text) and CLAIM_PATTERN.search(text):
            reasons.append(f"{side} input contains member and claim identifiers")
    return reasons


def _extract_text(path: Path) -> str:
    with path.open("rb") as handle:
        reader = PdfReader(handle)
        return "\n".join(page.extract_text() or "" for page in reader.pages)
