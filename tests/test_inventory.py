from __future__ import annotations

from benefits_compare.contracts import (
    DocumentArtifact,
    ExtractionStatus,
    PageArtifact,
    TableArtifact,
    TextBlock,
)
from benefits_compare.inventory import (
    BENEFIT_TAXONOMY,
    BENEFIT_TAXONOMY_VERSION,
    _repeated_page_texts,
    build_inventory,
)

SOURCE_SHA = "a" * 64


def test_inventory_detects_section_and_printed_page() -> None:
    doc = artifact_with_blocks("HEALTH BENEFITS", "Medical Benefits", "2026 Guide | 8")

    inventory = build_inventory(doc)
    evidence = next(item for item in inventory.evidence if item.excerpt == "2026 Guide | 8")

    assert inventory.sections[0].category == "coverage"
    assert inventory.sections[0].heading == "Medical Benefits"
    assert evidence.evidence_id == f"{SOURCE_SHA}:p1:block:2"
    assert evidence.printed_page == "8"


def test_text_and_table_evidence_ids_are_stable_from_source_anchors() -> None:
    base_inventory = build_inventory(stable_id_artifact())
    inserted_inventory = build_inventory(stable_id_artifact(with_unrelated_insertions=True))

    base_heading = next(
        item for item in base_inventory.evidence if item.excerpt == "Medical Benefits"
    )
    inserted_heading = next(
        item for item in inserted_inventory.evidence if item.excerpt == "Medical Benefits"
    )
    base_cell = next(item for item in base_inventory.evidence if item.excerpt == "$2,250")
    inserted_cell = next(item for item in inserted_inventory.evidence if item.excerpt == "$2,250")

    assert (
        base_heading.evidence_id
        == inserted_heading.evidence_id
        == f"{SOURCE_SHA}:p1:block:medical-heading"
    )
    assert (
        base_cell.evidence_id
        == inserted_cell.evidence_id
        == f"{SOURCE_SHA}:p1:table:medical-summary:r1:c1"
    )


def test_table_fact_keeps_plan_tier_network_and_population() -> None:
    inventory = build_inventory(medical_summary_artifact())

    fact = next(fact for fact in inventory.facts if fact.normalized_value == "2250 USD")

    assert fact.context == (
        "plan=HDHP 2250 | provision=annual deductible | "
        "network=in-network | population=team member only"
    )


def test_inventory_normalizes_qualifiers_and_ranges_without_losing_raw_values() -> None:
    inventory = build_inventory(medical_summary_artifact())
    facts = {fact.raw_value: fact for fact in inventory.facts if fact.raw_value is not None}

    deductible = facts["$500 individual / $1,000 family"]
    coinsurance = facts["20% after deductible"]
    pediatric = facts["13+"]
    exception = facts["Not covered except HSA plans"]

    assert deductible.normalized_value == "500 USD / 1000 USD"
    assert coinsurance.normalized_value == "20 PERCENT"
    assert "after deductible" in coinsurance.qualifiers
    assert pediatric.normalized_value == "AGE 13+"
    assert exception.normalized_value == "NOT COVERED"
    assert "except hsa plans" in exception.qualifiers


def test_footnote_body_normalization_is_stable_across_renumbering() -> None:
    first = build_inventory(
        footnote_artifact("$500 [1][2]", ("1 Includes labs", "2 Prior authorization required"))
    )
    second = build_inventory(
        footnote_artifact("$500 [1][2]", ("1 Prior authorization required", "2 Includes labs"))
    )

    first_fact = next(fact for fact in first.facts if fact.raw_value == "$500 [1][2]")
    second_fact = next(fact for fact in second.facts if fact.raw_value == "$500 [1][2]")

    assert first_fact.normalized_value == second_fact.normalized_value == "500 USD"
    assert (
        first_fact.qualifiers
        == second_fact.qualifiers
        == (
            "footnote:includes labs",
            "footnote:prior authorization required",
        )
    )


def test_footnote_evidence_ids_are_linked_to_fact_and_section() -> None:
    inventory = build_inventory(
        footnote_artifact("$500 [1][2]", ("1 Includes labs", "2 Prior authorization required"))
    )

    fact = next(fact for fact in inventory.facts if fact.raw_value == "$500 [1][2]")
    section = inventory.sections[0]
    evidence_ids = set(fact.evidence_ids)

    assert f"{SOURCE_SHA}:p1:table:0:r1:c1" in evidence_ids
    assert f"{SOURCE_SHA}:p1:block:footnote-1" in evidence_ids
    assert f"{SOURCE_SHA}:p1:block:footnote-2" in evidence_ids
    assert f"{SOURCE_SHA}:p1:block:footnote-1" in section.evidence_ids
    assert f"{SOURCE_SHA}:p1:block:footnote-2" in section.evidence_ids
    assert len(section.evidence_ids) == len(set(section.evidence_ids))


def test_repeated_header_footer_suppression_uses_top_bottom_bands_and_ceil_threshold() -> None:
    repeated_5 = _repeated_page_texts(
        repeated_band_artifact(page_count=5, repeated_pages=(1, 2), band="top")
    )
    repeated_6 = _repeated_page_texts(
        repeated_band_artifact(page_count=6, repeated_pages=(1, 2), band="top")
    )
    repeated_7 = _repeated_page_texts(
        repeated_band_artifact(page_count=7, repeated_pages=(1, 2, 3), band="bottom")
    )
    repeated_middle = _repeated_page_texts(
        repeated_band_artifact(page_count=6, repeated_pages=(1, 2, 3, 4, 5, 6), band="middle")
    )

    assert "repeated band text" in repeated_5
    assert "repeated band text" not in repeated_6
    assert "repeated band text" in repeated_7
    assert "repeated band text" not in repeated_middle


def test_two_page_band_text_requires_actual_recurrence_to_suppress() -> None:
    one_page_only = _repeated_page_texts(
        repeated_band_artifact(page_count=2, repeated_pages=(1,), band="top")
    )
    two_page_repeat = _repeated_page_texts(
        repeated_band_artifact(page_count=2, repeated_pages=(1, 2), band="top")
    )

    assert "repeated band text" not in one_page_only
    assert "repeated band text" in two_page_repeat


def test_taxonomy_vocabulary_is_versioned_and_covers_required_terms() -> None:
    assert BENEFIT_TAXONOMY_VERSION == "2026-08-15"

    expected = {
        "medical",
        "prescription",
        "pharmacy",
        "dental",
        "vision",
        "hsa",
        "hra",
        "fsa",
        "eligibility",
        "enrollment",
        "life",
        "ad&d",
        "disability",
        "accident",
        "critical illness",
        "hospital indemnity",
        "retirement",
        "pto",
        "leave",
    }

    actual = {term for terms in BENEFIT_TAXONOMY.values() for term in terms}

    assert expected <= actual
    inventory = build_inventory(artifact_with_blocks("VOLUNTARY BENEFITS", "Hospital Indemnity"))
    assert inventory.sections[0].category == "income-protection"


def test_inventory_normalizes_dates_counts_vendor_names_and_eligibility() -> None:
    inventory = build_inventory(context_and_normalization_artifact())
    facts = {fact.label: fact for fact in inventory.facts}

    assert facts["Coverage Effective Date"].normalized_value == "2026-01-01"
    assert facts["Coverage Effective Date"].value_type == "date"
    assert facts["Massage Visits"].normalized_value == "3 COUNT"
    assert facts["Massage Visits"].value_type == "count"
    assert facts["Administrator"].normalized_value == "Aetna"
    assert facts["Administrator"].value_type == "vendor"
    assert (
        facts["Eligibility"].normalized_value
        == "ELIGIBILITY: EMPLOYEES REGULARLY SCHEDULED TO WORK 30 HOURS PER WEEK"
    )
    assert facts["Eligibility"].value_type == "eligibility"
    assert facts["Coverage Effective Date"].context == (
        "plan=Aetna PPO | provision=coverage effective date | network=out-of-network | "
        "population=spouse only | scope=only | vendor=Aetna"
    )


def test_text_only_section_collects_unique_section_evidence() -> None:
    inventory = build_inventory(text_only_section_artifact())
    section = inventory.sections[0]

    assert section.evidence_ids == (
        f"{SOURCE_SHA}:p1:block:medical-heading",
        f"{SOURCE_SHA}:p1:block:medical-body",
    )


def artifact_with_blocks(*texts: str) -> DocumentArtifact:
    blocks = tuple(
        TextBlock(
            block_id=f"{SOURCE_SHA}:p1:block:{index}",
            pdf_page=1,
            bbox=(72.0, 72.0 + index * 18.0, 300.0, 86.0 + index * 18.0),
            text=text,
            font_size=18.0 if index == 0 else 16.0 if index == 1 else 10.0,
            font_name="Helvetica-Bold" if index < 2 else "Helvetica",
        )
        for index, text in enumerate(texts)
    )

    return document_from_pages(
        (
            PageArtifact(
                pdf_page=1,
                printed_page=None,
                blocks=blocks,
                tables=(),
                extraction_status=ExtractionStatus.TEXT,
            ),
        ),
        source_filename="old.pdf",
    )


def medical_summary_artifact() -> DocumentArtifact:
    blocks = (
        text_block("health-benefits", 1, "HEALTH BENEFITS", top=72.0, font_size=18.0, bold=True),
        text_block("medical-heading", 1, "Medical Benefits", top=94.0, font_size=16.0, bold=True),
        text_block("printed-page", 1, "2026 Guide | 8", top=730.0, font_size=10.0),
    )
    table = TableArtifact(
        table_id=f"{SOURCE_SHA}:p1:table:0",
        pdf_page=1,
        bbox=(72.0, 140.0, 520.0, 260.0),
        rows=(
            (
                "Provision",
                "HDHP 2250 Team Member Only In-Network",
                "HDHP 4500 Family Out-of-Network",
            ),
            ("Annual Deductible", "$2,250", "$500 individual / $1,000 family"),
            ("Coinsurance", "20% after deductible", "Not covered except HSA plans"),
            ("Pediatric Dental", "13+", ""),
        ),
    )

    return document_from_pages(
        (
            PageArtifact(
                pdf_page=1,
                printed_page=None,
                blocks=blocks,
                tables=(table,),
                extraction_status=ExtractionStatus.TEXT,
            ),
        ),
        source_filename="medical.pdf",
    )


def footnote_artifact(cell_value: str, footnotes: tuple[str, str]) -> DocumentArtifact:
    blocks = (
        text_block("health-benefits", 1, "HEALTH BENEFITS", top=72.0, font_size=18.0, bold=True),
        text_block("medical-heading", 1, "Medical Benefits", top=94.0, font_size=16.0, bold=True),
        text_block("footnote-1", 1, footnotes[0], top=280.0, font_size=9.0),
        text_block("footnote-2", 1, footnotes[1], top=296.0, font_size=9.0),
    )
    table = TableArtifact(
        table_id=f"{SOURCE_SHA}:p1:table:0",
        pdf_page=1,
        bbox=(72.0, 140.0, 520.0, 220.0),
        rows=(
            ("Provision", "HDHP 2250 Team Member Only In-Network"),
            ("Annual Deductible", cell_value),
        ),
    )

    return document_from_pages(
        (
            PageArtifact(
                pdf_page=1,
                printed_page="8",
                blocks=blocks,
                tables=(table,),
                extraction_status=ExtractionStatus.TEXT,
            ),
        ),
        source_filename="footnote.pdf",
    )


def stable_id_artifact(*, with_unrelated_insertions: bool = False) -> DocumentArtifact:
    blocks = [
        text_block("health-benefits", 1, "HEALTH BENEFITS", top=72.0, font_size=18.0, bold=True),
        text_block("medical-heading", 1, "Medical Benefits", top=94.0, font_size=16.0, bold=True),
        text_block("printed-page", 1, "2026 Guide | 8", top=730.0, font_size=10.0),
    ]
    tables = [
        TableArtifact(
            table_id=f"{SOURCE_SHA}:p1:table:medical-summary",
            pdf_page=1,
            bbox=(72.0, 140.0, 520.0, 220.0),
            rows=(
                ("Provision", "HDHP 2250 Team Member Only In-Network"),
                ("Annual Deductible", "$2,250"),
            ),
        )
    ]

    if with_unrelated_insertions:
        blocks.insert(0, text_block("cover-note", 1, "Cover Note", top=40.0, font_size=10.0))
        tables.insert(
            0,
            TableArtifact(
                table_id=f"{SOURCE_SHA}:p1:table:other",
                pdf_page=1,
                bbox=(72.0, 112.0, 300.0, 132.0),
                rows=(("Label", "Value"), ("Unused", "Ignore")),
            ),
        )

    return document_from_pages(
        (
            PageArtifact(
                pdf_page=1,
                printed_page="8",
                blocks=tuple(blocks),
                tables=tuple(tables),
                extraction_status=ExtractionStatus.TEXT,
            ),
        ),
        source_filename="stable.pdf",
    )


def repeated_band_artifact(
    page_count: int, repeated_pages: tuple[int, ...], band: str
) -> DocumentArtifact:
    pages = []
    for page_number in range(1, page_count + 1):
        blocks = [
            text_block(
                f"section-{page_number}",
                page_number,
                f"Medical Section {page_number}",
                top=120.0,
                font_size=16.0,
                bold=True,
            ),
            text_block(
                f"body-{page_number}",
                page_number,
                f"Coverage body {page_number}",
                top=220.0,
                font_size=11.0,
            ),
            text_block(
                f"footer-a-{page_number}",
                page_number,
                f"Footer A {page_number}",
                top=700.0,
                font_size=9.0,
            ),
            text_block(
                f"footer-b-{page_number}",
                page_number,
                f"Footer B {page_number}",
                top=730.0,
                font_size=9.0,
            ),
        ]
        if page_number in repeated_pages:
            if band == "top":
                blocks.insert(
                    0,
                    text_block(
                        f"repeat-{page_number}",
                        page_number,
                        "Repeated Band Text",
                        top=20.0,
                        font_size=10.0,
                    ),
                )
            elif band == "bottom":
                blocks.append(
                    text_block(
                        f"repeat-{page_number}",
                        page_number,
                        "Repeated Band Text",
                        top=760.0,
                        font_size=10.0,
                    )
                )
            else:
                blocks.append(
                    text_block(
                        f"repeat-{page_number}",
                        page_number,
                        "Repeated Band Text",
                        top=300.0,
                        font_size=10.0,
                    )
                )
        pages.append(
            PageArtifact(
                pdf_page=page_number,
                printed_page=str(page_number),
                blocks=tuple(blocks),
                tables=(),
                extraction_status=ExtractionStatus.TEXT,
            )
        )

    return document_from_pages(tuple(pages), source_filename=f"repeat-{page_count}.pdf")


def context_and_normalization_artifact() -> DocumentArtifact:
    blocks = (
        text_block(
            "voluntary-benefits", 1, "VOLUNTARY BENEFITS", top=72.0, font_size=18.0, bold=True
        ),
        text_block(
            "wellbeing-heading", 1, "Wellbeing Program", top=94.0, font_size=16.0, bold=True
        ),
    )
    table = TableArtifact(
        table_id=f"{SOURCE_SHA}:p1:table:1",
        pdf_page=1,
        bbox=(72.0, 140.0, 520.0, 280.0),
        rows=(
            ("Provision", "Aetna PPO Spouse Only Out-of-Network"),
            ("Coverage Effective Date", "01/01/2026"),
            ("Massage Visits", "3 visits per year"),
            ("Administrator", "Aetna"),
            ("Eligibility", "Employees regularly scheduled to work 30 hours per week"),
        ),
    )

    return document_from_pages(
        (
            PageArtifact(
                pdf_page=1,
                printed_page="14",
                blocks=blocks,
                tables=(table,),
                extraction_status=ExtractionStatus.TEXT,
            ),
        ),
        source_filename="context.pdf",
    )


def text_only_section_artifact() -> DocumentArtifact:
    blocks = (
        text_block("medical-heading", 1, "Medical Benefits", top=94.0, font_size=16.0, bold=True),
        text_block(
            "medical-body",
            1,
            "Office visit coverage applies after enrollment.",
            top=130.0,
            font_size=11.0,
        ),
    )

    return document_from_pages(
        (
            PageArtifact(
                pdf_page=1,
                printed_page="8",
                blocks=blocks,
                tables=(),
                extraction_status=ExtractionStatus.TEXT,
            ),
        ),
        source_filename="text-only.pdf",
    )


def document_from_pages(
    pages: tuple[PageArtifact, ...], *, source_filename: str
) -> DocumentArtifact:
    return DocumentArtifact(
        source_path=f"/tmp/{source_filename}",
        source_filename=source_filename,
        source_sha256=SOURCE_SHA,
        page_count=len(pages),
        pages=pages,
        complete=True,
    )


def text_block(
    suffix: str,
    pdf_page: int,
    text: str,
    *,
    top: float,
    font_size: float,
    bold: bool = False,
) -> TextBlock:
    return TextBlock(
        block_id=f"{SOURCE_SHA}:p{pdf_page}:block:{suffix}",
        pdf_page=pdf_page,
        bbox=(72.0, top, 400.0, top + 14.0),
        text=text,
        font_size=font_size,
        font_name="Helvetica-Bold" if bold else "Helvetica",
    )
