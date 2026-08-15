from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from benefits_compare.contracts import (
    BenefitFact,
    BenefitSection,
    DocumentArtifact,
    DocumentInventory,
    EvidenceRef,
    TableContext,
    TextBlock,
)

BENEFIT_TAXONOMY_VERSION = "2026-08-15"
BENEFIT_TAXONOMY: dict[str, tuple[str, ...]] = {
    "coverage": ("medical", "prescription", "pharmacy", "dental", "vision"),
    "funding": ("hsa", "hra", "fsa"),
    "eligibility": ("eligibility", "enrollment"),
    "income-protection": (
        "life",
        "ad&d",
        "disability",
        "accident",
        "critical illness",
        "hospital indemnity",
    ),
    "retirement": ("retirement",),
    "leave": ("pto", "leave"),
}

PRINTED_PAGE_PATTERNS = (
    re.compile(r"^Printed Page (?P<page>\S+)$", re.IGNORECASE),
    re.compile(r"^[^|]+?\|\s*(?P<page>\d+[A-Za-z]?)$"),
)
FOOTNOTE_PATTERN = re.compile(r"^(?P<marker>\d+)[\).]?\s+(?P<body>.+)$")
FOOTNOTE_MARKER_PATTERN = re.compile(r"\[(?P<marker>\d+)\]")
DATE_PATTERN = re.compile(r"^(?P<month>\d{1,2})/(?P<day>\d{1,2})/(?P<year>\d{4})$")
COUNT_PATTERN = re.compile(
    r"^(?P<count>\d+)\s+(?:visit|visits|day|days|hour|hours|session|sessions)\b", re.IGNORECASE
)
AGE_PATTERN = re.compile(r"^\d+\+$")
WHITESPACE_PATTERN = re.compile(r"\s+")

HEADER_FOOTER_BLOCKS = 2
MAX_HEADER_FONT_SIZE = 12.0
VENDOR_NAMES = {
    "aetna",
    "anthem",
    "bcbs",
    "cigna",
    "kaiser",
    "maxorplus",
    "oshi",
    "uhc",
    "unitedhealthcare",
    "vytlone",
}
VENDOR_LABELS = {"administrator", "carrier", "vendor"}


@dataclass(frozen=True)
class SectionState:
    section_id: str
    heading: str
    category: str
    parent_heading: str | None
    page_start: int
    page_end: int


@dataclass(frozen=True)
class FootnoteRef:
    body: str
    evidence_id: str


@dataclass(frozen=True)
class NormalizedFact:
    normalized_value: str | None
    value_type: str
    qualifiers: tuple[str, ...]
    footnote_evidence_ids: tuple[str, ...]


def build_inventory(document: DocumentArtifact) -> DocumentInventory:
    repeated_texts = _repeated_page_texts(document)
    section_states, page_sections = _identify_sections(document, repeated_texts)
    evidence, evidence_by_anchor, section_evidence_ids = _build_text_evidence(
        document=document,
        page_sections=page_sections,
        repeated_texts=repeated_texts,
    )
    facts, table_evidence, section_fact_ids, table_section_evidence_ids = _build_table_facts(
        document=document,
        page_sections=page_sections,
        evidence_by_anchor=evidence_by_anchor,
    )
    evidence.extend(table_evidence)

    for section_id, evidence_ids in table_section_evidence_ids.items():
        target = section_evidence_ids.setdefault(section_id, [])
        for evidence_id in evidence_ids:
            _append_unique(target, evidence_id)

    sections = tuple(
        BenefitSection(
            section_id=state.section_id,
            heading=state.heading,
            category=state.category,
            parent_heading=state.parent_heading,
            page_start=state.page_start,
            page_end=state.page_end,
            fact_ids=tuple(section_fact_ids.get(state.section_id, ())),
            evidence_ids=tuple(section_evidence_ids.get(state.section_id, ())),
        )
        for state in section_states
    )

    warnings = () if sections else ("no benefit sections detected",)
    return DocumentInventory(
        document=document,
        sections=sections,
        facts=tuple(facts),
        evidence=tuple(evidence),
        warnings=warnings,
    )


def _identify_sections(
    document: DocumentArtifact,
    repeated_texts: set[str],
) -> tuple[list[SectionState], dict[int, SectionState | None]]:
    sections: list[SectionState] = []
    page_sections: dict[int, SectionState | None] = {}
    active_parent: str | None = None
    active_section: SectionState | None = None

    for page in document.pages:
        page_section = active_section
        for block in page.blocks:
            text = block.text.strip()
            normalized = _normalize_key(text)
            if not text or normalized in repeated_texts:
                continue
            if _is_footer_or_printed_page(text) or FOOTNOTE_PATTERN.match(text):
                continue
            if not _looks_like_heading(block):
                continue
            if _is_parent_heading(block):
                active_parent = text
                continue

            state = SectionState(
                section_id=f"sec:{block.block_id}",
                heading=text,
                category=_category_for_heading(text, active_parent),
                parent_heading=active_parent,
                page_start=page.pdf_page,
                page_end=page.pdf_page,
            )
            sections.append(state)
            active_section = state
            page_section = state

        if active_section is not None and page_section is active_section:
            active_section = SectionState(
                section_id=active_section.section_id,
                heading=active_section.heading,
                category=active_section.category,
                parent_heading=active_section.parent_heading,
                page_start=active_section.page_start,
                page_end=page.pdf_page,
            )
            sections[-1] = active_section
            page_section = active_section

        page_sections[page.pdf_page] = page_section

    return sections, page_sections


def _build_text_evidence(
    *,
    document: DocumentArtifact,
    page_sections: dict[int, SectionState | None],
    repeated_texts: set[str],
) -> tuple[list[EvidenceRef], dict[tuple[int, str], str], dict[str, list[str]]]:
    evidence: list[EvidenceRef] = []
    evidence_by_anchor: dict[tuple[int, str], str] = {}
    section_evidence_ids: dict[str, list[str]] = {}

    for page in document.pages:
        printed_page = page.printed_page or _printed_page_from_blocks(page.blocks)
        section = page_sections.get(page.pdf_page)
        section_path = _section_path(section)

        for block in page.blocks:
            evidence_id = block.block_id
            evidence.append(
                EvidenceRef(
                    evidence_id=evidence_id,
                    source_filename=document.source_filename,
                    source_sha256=document.source_sha256,
                    pdf_page=page.pdf_page,
                    printed_page=printed_page,
                    section_path=section_path,
                    excerpt=block.text,
                    extraction_method="text-block",
                    table_context=None,
                )
            )
            evidence_by_anchor[(page.pdf_page, block.block_id)] = evidence_id

            if section is None:
                continue
            if _should_link_block_to_section(block, repeated_texts):
                _append_unique(section_evidence_ids.setdefault(section.section_id, []), evidence_id)

    return evidence, evidence_by_anchor, section_evidence_ids


def _build_table_facts(
    *,
    document: DocumentArtifact,
    page_sections: dict[int, SectionState | None],
    evidence_by_anchor: dict[tuple[int, str], str],
) -> tuple[list[BenefitFact], list[EvidenceRef], dict[str, list[str]], dict[str, list[str]]]:
    facts: list[BenefitFact] = []
    evidence: list[EvidenceRef] = []
    section_fact_ids: dict[str, list[str]] = {}
    section_evidence_ids: dict[str, list[str]] = {}

    for page in document.pages:
        section = page_sections.get(page.pdf_page)
        if section is None:
            continue

        printed_page = page.printed_page or _printed_page_from_blocks(page.blocks)
        footnotes = _footnotes_for_page(page.blocks, evidence_by_anchor, page.pdf_page)
        section_path = _section_path(section)

        for table in page.tables:
            if not table.rows:
                continue

            headers = table.rows[0]
            for row_index, row in enumerate(table.rows[1:], start=1):
                if not row or not row[0].strip():
                    continue

                row_label = row[0].strip()
                for column_index, raw_cell in enumerate(row[1:], start=1):
                    if column_index >= len(headers):
                        continue
                    raw_value = raw_cell.strip()
                    if not raw_value:
                        continue

                    header = headers[column_index].strip()
                    parsed = _normalize_fact_value(row_label, raw_value, footnotes)
                    evidence_id = _table_cell_evidence_id(table.table_id, row_index, column_index)
                    fact_id = f"fact:{evidence_id}"

                    table_context = TableContext(
                        table_id=table.table_id,
                        row_index=row_index,
                        column_index=column_index,
                        row_labels=(row_label,),
                        column_labels=(header,),
                    )
                    evidence.append(
                        EvidenceRef(
                            evidence_id=evidence_id,
                            source_filename=document.source_filename,
                            source_sha256=document.source_sha256,
                            pdf_page=page.pdf_page,
                            printed_page=printed_page,
                            section_path=section_path,
                            excerpt=raw_value,
                            extraction_method="table-cell",
                            table_context=table_context,
                        )
                    )

                    evidence_ids = (evidence_id, *parsed.footnote_evidence_ids)
                    facts.append(
                        BenefitFact(
                            fact_id=fact_id,
                            section_id=section.section_id,
                            label=row_label,
                            raw_value=raw_value,
                            normalized_value=parsed.normalized_value,
                            value_type=parsed.value_type,
                            context=_build_context_string(header, row_label),
                            qualifiers=parsed.qualifiers,
                            evidence_ids=evidence_ids,
                        )
                    )
                    section_fact_ids.setdefault(section.section_id, []).append(fact_id)
                    target_evidence = section_evidence_ids.setdefault(section.section_id, [])
                    for linked_evidence_id in evidence_ids:
                        _append_unique(target_evidence, linked_evidence_id)

    return facts, evidence, section_fact_ids, section_evidence_ids


def _normalize_fact_value(
    row_label: str,
    raw_value: str,
    footnotes: dict[str, FootnoteRef],
) -> NormalizedFact:
    markers = FOOTNOTE_MARKER_PATTERN.findall(raw_value)
    value_without_markers = WHITESPACE_PATTERN.sub(
        " ", FOOTNOTE_MARKER_PATTERN.sub("", raw_value)
    ).strip()
    lower_value = value_without_markers.lower()
    normalized_row_label = _normalize_key(row_label)

    qualifiers: list[str] = []
    if "after deductible" in lower_value:
        qualifiers.append("after deductible")
    if "except " in lower_value:
        qualifiers.append(_normalize_key(lower_value[lower_value.index("except ") :]))

    footnote_refs = sorted(
        (footnotes[marker] for marker in markers if marker in footnotes), key=lambda ref: ref.body
    )
    qualifiers.extend(f"footnote:{ref.body}" for ref in footnote_refs)
    footnote_evidence_ids = tuple(ref.evidence_id for ref in footnote_refs)
    unique_qualifiers = tuple(dict.fromkeys(qualifiers))

    if "not covered" in lower_value:
        return NormalizedFact("NOT COVERED", "text", unique_qualifiers, footnote_evidence_ids)

    if _is_currency_range(value_without_markers):
        amounts = [
            _format_currency(match.group(0))
            for match in re.finditer(r"\$\s*\d[\d,]*(?:\.\d+)?", value_without_markers)
        ]
        return NormalizedFact(
            " / ".join(amounts), "currency_range", unique_qualifiers, footnote_evidence_ids
        )

    if currency_match := re.search(r"\$\s*\d[\d,]*(?:\.\d+)?", value_without_markers):
        return NormalizedFact(
            _format_currency(currency_match.group(0)),
            "currency",
            unique_qualifiers,
            footnote_evidence_ids,
        )

    if percentage_match := re.search(r"(\d+(?:\.\d+)?)\s*%", value_without_markers):
        percentage = _format_decimal(Decimal(percentage_match.group(1)))
        return NormalizedFact(
            f"{percentage} PERCENT", "percentage", unique_qualifiers, footnote_evidence_ids
        )

    if DATE_PATTERN.match(value_without_markers):
        month_text, day_text, year_text = value_without_markers.split("/")
        parsed = date(int(year_text), int(month_text), int(day_text))
        return NormalizedFact(parsed.isoformat(), "date", unique_qualifiers, footnote_evidence_ids)

    if count_match := COUNT_PATTERN.match(value_without_markers):
        return NormalizedFact(
            f"{count_match.group('count')} COUNT", "count", unique_qualifiers, footnote_evidence_ids
        )

    if AGE_PATTERN.fullmatch(value_without_markers):
        return NormalizedFact(
            f"AGE {value_without_markers}", "age", unique_qualifiers, footnote_evidence_ids
        )

    if normalized_row_label in VENDOR_LABELS:
        return NormalizedFact(
            _title_case_words(value_without_markers),
            "vendor",
            unique_qualifiers,
            footnote_evidence_ids,
        )

    if (
        normalized_row_label == "eligibility"
        or "hours per week" in lower_value
        or "waiting period" in lower_value
    ):
        return NormalizedFact(
            f"ELIGIBILITY: {value_without_markers.upper()}",
            "eligibility",
            unique_qualifiers,
            footnote_evidence_ids,
        )

    if value_without_markers:
        return NormalizedFact(
            value_without_markers.upper(), "text", unique_qualifiers, footnote_evidence_ids
        )

    return NormalizedFact(None, "text", unique_qualifiers, footnote_evidence_ids)


def _build_context_string(header: str, row_label: str) -> str:
    values = _parse_column_header(header)
    parts = [
        f"plan={values['plan']}",
        f"provision={_normalize_key(row_label)}",
        f"network={values['network']}",
        f"population={values['population']}",
    ]
    if values["scope"] is not None:
        parts.append(f"scope={values['scope']}")
    if values["vendor"] is not None:
        parts.append(f"vendor={values['vendor']}")
    return " | ".join(parts)


def _parse_column_header(header: str) -> dict[str, str | None]:
    cleaned = WHITESPACE_PATTERN.sub(" ", header).strip()
    lower = cleaned.lower()

    network = "unspecified"
    if "in-network" in lower:
        network = "in-network"
    elif "out-of-network" in lower:
        network = "out-of-network"

    population = "unspecified"
    for candidate in ("team member only", "employee only", "spouse only", "family"):
        if candidate in lower:
            population = candidate
            break

    vendor = None
    vendor_candidate = cleaned.split(" ", 1)[0]
    if _normalize_key(vendor_candidate) in VENDOR_NAMES:
        vendor = vendor_candidate

    scope = "only" if "spouse only" in lower else None

    plan = cleaned
    trim_markers = (
        " In-Network",
        " Out-of-Network",
        " Team Member Only",
        " Employee Only",
        " Spouse Only",
        " Family",
    )
    trim_index = len(cleaned)
    for marker in trim_markers:
        index = cleaned.find(marker)
        if index != -1:
            trim_index = min(trim_index, index)
    plan = cleaned[:trim_index].strip() or cleaned

    return {
        "plan": plan,
        "network": network,
        "population": population,
        "scope": scope,
        "vendor": vendor,
    }


def _printed_page_from_blocks(blocks: tuple[TextBlock, ...]) -> str | None:
    for block in blocks:
        for pattern in PRINTED_PAGE_PATTERNS:
            match = pattern.match(block.text.strip())
            if match:
                return match.group("page")
    return None


def _footnotes_for_page(
    blocks: tuple[TextBlock, ...],
    evidence_by_anchor: dict[tuple[int, str], str],
    pdf_page: int,
) -> dict[str, FootnoteRef]:
    footnotes: dict[str, FootnoteRef] = {}
    for block in blocks:
        match = FOOTNOTE_PATTERN.match(block.text.strip())
        if not match:
            continue
        evidence_id = evidence_by_anchor.get((pdf_page, block.block_id))
        if evidence_id is None:
            continue
        footnotes[match.group("marker")] = FootnoteRef(
            body=_normalize_key(match.group("body")),
            evidence_id=evidence_id,
        )
    return footnotes


def _repeated_page_texts(document: DocumentArtifact) -> set[str]:
    if len(document.pages) < 2:
        return set()

    counts: Counter[str] = Counter()
    for page in document.pages:
        band_texts = {
            _normalize_key(block.text)
            for block in _header_footer_band_blocks(page.blocks)
            if block.text.strip()
        }
        counts.update(band_texts)

    minimum_pages = max(2, math.ceil(len(document.pages) * 0.4))
    return {text for text, count in counts.items() if count >= minimum_pages}


def _header_footer_band_blocks(blocks: tuple[TextBlock, ...]) -> tuple[TextBlock, ...]:
    if not blocks:
        return ()

    ordered = sorted(blocks, key=lambda block: (block.bbox[1], block.bbox[0]))
    candidates: list[TextBlock] = []
    head = ordered[:HEADER_FOOTER_BLOCKS]
    tail = ordered[-HEADER_FOOTER_BLOCKS:]
    for block in (*head, *tail):
        if _is_band_candidate(block):
            candidates.append(block)
    return tuple(candidates)


def _is_band_candidate(block: TextBlock) -> bool:
    if block.font_size is None:
        return True
    return block.font_size <= MAX_HEADER_FONT_SIZE


def _looks_like_heading(block: TextBlock) -> bool:
    text = block.text.strip()
    if len(text) > 80 or any(character.isdigit() for character in text):
        return False
    if block.font_size is not None and block.font_size >= 14:
        return True
    if block.font_name and "bold" in block.font_name.lower():
        return True
    return text.isupper() or _is_title_case(text)


def _is_parent_heading(block: TextBlock) -> bool:
    text = block.text.strip()
    return text.isupper() and len(text.split()) <= 4


def _category_for_heading(heading: str, parent_heading: str | None) -> str:
    text = " ".join(part for part in (parent_heading, heading) if part).lower()
    for category, terms in BENEFIT_TAXONOMY.items():
        if any(term in text for term in terms):
            return category
    return "coverage"


def _section_path(section: SectionState | None) -> tuple[str, ...]:
    if section is None:
        return ()
    if section.parent_heading is None:
        return (section.heading,)
    return (section.parent_heading, section.heading)


def _should_link_block_to_section(block: TextBlock, repeated_texts: set[str]) -> bool:
    text = block.text.strip()
    if not text:
        return False
    if _is_footer_or_printed_page(text):
        return False
    return _normalize_key(text) not in repeated_texts


def _is_footer_or_printed_page(text: str) -> bool:
    return any(pattern.match(text.strip()) for pattern in PRINTED_PAGE_PATTERNS)


def _is_title_case(text: str) -> bool:
    words = [word for word in re.split(r"\s+", text) if word]
    return bool(words) and all(word[:1].isupper() for word in words if word[0].isalpha())


def _normalize_key(text: str) -> str:
    return WHITESPACE_PATTERN.sub(" ", text.strip().lower())


def _is_currency_range(value: str) -> bool:
    return value.count("$") > 1 and "/" in value


def _format_currency(raw: str) -> str:
    value = Decimal(raw.replace("$", "").replace(",", "").strip())
    return f"{_format_decimal(value)} USD"


def _format_decimal(value: Decimal) -> str:
    normalized = value.normalize()
    text = format(normalized, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _table_cell_evidence_id(table_id: str, row_index: int, column_index: int) -> str:
    return f"{table_id}:r{row_index}:c{column_index}"


def _title_case_words(value: str) -> str:
    return " ".join(part[:1].upper() + part[1:].lower() if part else part for part in value.split())


def _append_unique(items: list[str], value: str) -> None:
    if value not in items:
        items.append(value)
