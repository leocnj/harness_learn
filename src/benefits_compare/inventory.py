from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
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

PRINTED_PAGE_PATTERNS = (
    re.compile(r"^Printed Page (?P<page>\S+)$", re.IGNORECASE),
    re.compile(r"^[^|]+?\|\s*(?P<page>\d+[A-Za-z]?)$"),
)
FOOTNOTE_PATTERN = re.compile(r"^(?P<marker>\d+)[\).]?\s+(?P<body>.+)$")
FOOTNOTE_MARKER_PATTERN = re.compile(r"\[(?P<marker>\d+)\]")
WHITESPACE_PATTERN = re.compile(r"\s+")

SECTION_CATEGORY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("coverage", ("medical", "prescription", "pharmacy", "dental", "vision")),
    ("funding", ("hsa", "hra", "fsa")),
    ("eligibility", ("eligibility", "enrollment")),
    ("income-protection", ("life", "ad&d", "disability", "accident", "critical illness")),
    ("leave", ("pto", "leave")),
    ("retirement", ("retirement",)),
)


@dataclass(frozen=True)
class SectionState:
    section_id: str
    heading: str
    category: str
    parent_heading: str | None
    page_start: int
    page_end: int


def build_inventory(document: DocumentArtifact) -> DocumentInventory:
    repeated_texts = _repeated_page_texts(document)
    section_states, page_sections = _identify_sections(document, repeated_texts)
    evidence, evidence_by_anchor = _build_text_evidence(document, page_sections)
    facts, table_evidence, section_fact_ids, section_evidence_ids = _build_table_facts(
        document=document,
        page_sections=page_sections,
        evidence_by_anchor=evidence_by_anchor,
    )
    evidence += table_evidence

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

    warnings: list[str] = []
    if not sections:
        warnings.append("no benefit sections detected")

    return DocumentInventory(
        document=document,
        sections=sections,
        facts=tuple(facts),
        evidence=tuple(evidence),
        warnings=tuple(warnings),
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
                section_id=f"sec-{len(sections)}",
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
    document: DocumentArtifact,
    page_sections: dict[int, SectionState | None],
) -> tuple[list[EvidenceRef], dict[tuple[int, str], str]]:
    evidence: list[EvidenceRef] = []
    evidence_by_anchor: dict[tuple[int, str], str] = {}
    counter = 0

    for page in document.pages:
        printed_page = page.printed_page or _printed_page_from_blocks(page.blocks)
        section = page_sections.get(page.pdf_page)
        section_path = _section_path(section)
        for block in page.blocks:
            evidence_id = f"ev-text-{counter}"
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
            counter += 1

    return evidence, evidence_by_anchor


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
    evidence_counter = 0
    fact_counter = 0

    for page in document.pages:
        section = page_sections.get(page.pdf_page)
        if section is None:
            continue

        printed_page = page.printed_page or _printed_page_from_blocks(page.blocks)
        footnotes = _footnotes_for_page(page.blocks)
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
                    if not raw_cell.strip():
                        continue

                    header = headers[column_index].strip()
                    raw_value = raw_cell.strip()
                    parsed = _normalize_fact_value(raw_value, footnotes)
                    evidence_id = f"ev-table-{evidence_counter}"
                    fact_id = f"fact-{fact_counter}"
                    evidence_counter += 1
                    fact_counter += 1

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

                    fact = BenefitFact(
                        fact_id=fact_id,
                        section_id=section.section_id,
                        label=row_label,
                        raw_value=raw_value,
                        normalized_value=parsed.normalized_value,
                        value_type=parsed.value_type,
                        context=_build_context_string(header, row_label),
                        qualifiers=parsed.qualifiers,
                        evidence_ids=(evidence_id,),
                    )
                    facts.append(fact)
                    section_fact_ids.setdefault(section.section_id, []).append(fact_id)
                    section_evidence_ids.setdefault(section.section_id, []).append(evidence_id)

            heading_evidence_id = _find_heading_evidence_id(document, evidence_by_anchor, page.pdf_page, section.heading)
            if heading_evidence_id is not None:
                section_evidence_ids.setdefault(section.section_id, []).append(heading_evidence_id)

    return facts, evidence, section_fact_ids, section_evidence_ids


@dataclass(frozen=True)
class NormalizedFact:
    normalized_value: str | None
    value_type: str
    qualifiers: tuple[str, ...]


def _normalize_fact_value(raw_value: str, footnotes: dict[str, str]) -> NormalizedFact:
    markers = FOOTNOTE_MARKER_PATTERN.findall(raw_value)
    value_without_markers = WHITESPACE_PATTERN.sub(" ", FOOTNOTE_MARKER_PATTERN.sub("", raw_value)).strip()
    lower = value_without_markers.lower()

    qualifiers: list[str] = []
    if "after deductible" in lower:
        qualifiers.append("after deductible")
    if "except " in lower:
        qualifiers.append(_normalize_key(lower[lower.index("except ") :]))

    if markers:
        qualifiers.extend(sorted(f"footnote:{footnotes[marker]}" for marker in markers if marker in footnotes))

    if "not covered" in lower:
        return NormalizedFact("NOT COVERED", "text", tuple(dict.fromkeys(qualifiers)))

    if _is_currency_range(value_without_markers):
        amounts = [
            _format_currency(match.group(0))
            for match in re.finditer(r"\$\s*\d[\d,]*(?:\.\d+)?", value_without_markers)
        ]
        return NormalizedFact(" / ".join(amounts), "currency_range", tuple(dict.fromkeys(qualifiers)))

    if currency_match := re.search(r"\$\s*\d[\d,]*(?:\.\d+)?", value_without_markers):
        return NormalizedFact(_format_currency(currency_match.group(0)), "currency", tuple(dict.fromkeys(qualifiers)))

    if percentage_match := re.search(r"(\d+(?:\.\d+)?)\s*%", value_without_markers):
        percentage = _format_decimal(Decimal(percentage_match.group(1)))
        return NormalizedFact(f"{percentage} PERCENT", "percentage", tuple(dict.fromkeys(qualifiers)))

    if re.fullmatch(r"\d+\+", value_without_markers):
        return NormalizedFact(f"AGE {value_without_markers}", "age", tuple(dict.fromkeys(qualifiers)))

    if value_without_markers:
        return NormalizedFact(value_without_markers.upper(), "text", tuple(dict.fromkeys(qualifiers)))

    return NormalizedFact(None, "text", tuple(dict.fromkeys(qualifiers)))


def _build_context_string(header: str, row_label: str) -> str:
    values = _parse_column_header(header)
    parts = [
        f"plan={values['plan']}",
        f"provision={_normalize_key(row_label)}",
        f"network={values['network']}",
        f"population={values['population']}",
    ]
    return " | ".join(parts)


def _parse_column_header(header: str) -> dict[str, str]:
    cleaned = WHITESPACE_PATTERN.sub(" ", header).strip()
    lower = cleaned.lower()

    network = "unspecified"
    if "in-network" in lower:
        network = "in-network"
    elif "out-of-network" in lower:
        network = "out-of-network"

    population = "unspecified"
    for candidate in ("team member only", "employee only", "family"):
        if candidate in lower:
            population = candidate
            break

    plan = cleaned
    network_index = len(cleaned)
    for marker in (" In-Network", " Out-of-Network", " Team Member Only", " Employee Only", " Family"):
        index = cleaned.find(marker)
        if index != -1:
            network_index = min(network_index, index)
    plan = cleaned[:network_index].strip() or cleaned

    return {"plan": plan, "network": network, "population": population}


def _find_heading_evidence_id(
    document: DocumentArtifact,
    evidence_by_anchor: dict[tuple[int, str], str],
    pdf_page: int,
    heading: str,
) -> str | None:
    for page in document.pages:
        if page.pdf_page != pdf_page:
            continue
        for block in page.blocks:
            if block.text == heading:
                return evidence_by_anchor.get((pdf_page, block.block_id))
    return None


def _printed_page_from_blocks(blocks: tuple[TextBlock, ...]) -> str | None:
    for block in blocks:
        for pattern in PRINTED_PAGE_PATTERNS:
            match = pattern.match(block.text.strip())
            if match:
                return match.group("page")
    return None


def _footnotes_for_page(blocks: tuple[TextBlock, ...]) -> dict[str, str]:
    footnotes: dict[str, str] = {}
    for block in blocks:
        match = FOOTNOTE_PATTERN.match(block.text.strip())
        if match:
            footnotes[match.group("marker")] = _normalize_key(match.group("body"))
    return footnotes


def _repeated_page_texts(document: DocumentArtifact) -> set[str]:
    counts: Counter[str] = Counter()
    for page in document.pages:
        unique_texts = {_normalize_key(block.text) for block in page.blocks if block.text.strip()}
        counts.update(unique_texts)

    minimum_pages = max(2, int(len(document.pages) * 0.4))
    return {text for text, count in counts.items() if count >= minimum_pages}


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
    for category, keywords in SECTION_CATEGORY_RULES:
        if any(keyword in text for keyword in keywords):
            return category
    return "coverage"


def _section_path(section: SectionState | None) -> tuple[str, ...]:
    if section is None:
        return ()
    if section.parent_heading is None:
        return (section.heading,)
    return (section.parent_heading, section.heading)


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
