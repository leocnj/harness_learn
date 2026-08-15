from __future__ import annotations

from benefits_compare.contracts import (
    DocumentArtifact,
    ExtractionStatus,
    PageArtifact,
    TableArtifact,
    TextBlock,
)
from benefits_compare.inventory import build_inventory

SOURCE_SHA = "a" * 64


def test_inventory_detects_section_and_printed_page() -> None:
    doc = artifact_with_blocks("HEALTH BENEFITS", "Medical Benefits", "2026 Guide | 8")

    inventory = build_inventory(doc)
    evidence = {item.evidence_id: item for item in inventory.evidence}

    assert inventory.sections[0].category == "coverage"
    assert inventory.sections[0].heading == "Medical Benefits"
    assert evidence["ev-text-2"].printed_page == "8"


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
    first = build_inventory(footnote_artifact("$500 [1][2]", ("1 Includes labs", "2 Prior authorization required")))
    second = build_inventory(footnote_artifact("$500 [1][2]", ("1 Prior authorization required", "2 Includes labs")))

    first_fact = next(fact for fact in first.facts if fact.raw_value == "$500 [1][2]")
    second_fact = next(fact for fact in second.facts if fact.raw_value == "$500 [1][2]")

    assert first_fact.normalized_value == second_fact.normalized_value == "500 USD"
    assert first_fact.qualifiers == second_fact.qualifiers == (
        "footnote:includes labs",
        "footnote:prior authorization required",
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

    return DocumentArtifact(
        source_path="/tmp/old.pdf",
        source_filename="old.pdf",
        source_sha256=SOURCE_SHA,
        page_count=1,
        pages=(
            PageArtifact(
                pdf_page=1,
                printed_page=None,
                blocks=blocks,
                tables=(),
                extraction_status=ExtractionStatus.TEXT,
            ),
        ),
        complete=True,
    )


def medical_summary_artifact() -> DocumentArtifact:
    blocks = (
        TextBlock(
            block_id=f"{SOURCE_SHA}:p1:block:0",
            pdf_page=1,
            bbox=(72.0, 72.0, 280.0, 88.0),
            text="HEALTH BENEFITS",
            font_size=18.0,
            font_name="Helvetica-Bold",
        ),
        TextBlock(
            block_id=f"{SOURCE_SHA}:p1:block:1",
            pdf_page=1,
            bbox=(72.0, 94.0, 280.0, 110.0),
            text="Medical Benefits",
            font_size=16.0,
            font_name="Helvetica-Bold",
        ),
        TextBlock(
            block_id=f"{SOURCE_SHA}:p1:block:2",
            pdf_page=1,
            bbox=(72.0, 730.0, 240.0, 744.0),
            text="2026 Guide | 8",
            font_size=10.0,
            font_name="Helvetica",
        ),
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

    return DocumentArtifact(
        source_path="/tmp/medical.pdf",
        source_filename="medical.pdf",
        source_sha256=SOURCE_SHA,
        page_count=1,
        pages=(
            PageArtifact(
                pdf_page=1,
                printed_page=None,
                blocks=blocks,
                tables=(table,),
                extraction_status=ExtractionStatus.TEXT,
            ),
        ),
        complete=True,
    )


def footnote_artifact(cell_value: str, footnotes: tuple[str, str]) -> DocumentArtifact:
    blocks = (
        TextBlock(
            block_id=f"{SOURCE_SHA}:p1:block:0",
            pdf_page=1,
            bbox=(72.0, 72.0, 280.0, 88.0),
            text="HEALTH BENEFITS",
            font_size=18.0,
            font_name="Helvetica-Bold",
        ),
        TextBlock(
            block_id=f"{SOURCE_SHA}:p1:block:1",
            pdf_page=1,
            bbox=(72.0, 94.0, 280.0, 110.0),
            text="Medical Benefits",
            font_size=16.0,
            font_name="Helvetica-Bold",
        ),
        TextBlock(
            block_id=f"{SOURCE_SHA}:p1:block:2",
            pdf_page=1,
            bbox=(72.0, 280.0, 300.0, 294.0),
            text=footnotes[0],
            font_size=9.0,
            font_name="Helvetica",
        ),
        TextBlock(
            block_id=f"{SOURCE_SHA}:p1:block:3",
            pdf_page=1,
            bbox=(72.0, 296.0, 340.0, 310.0),
            text=footnotes[1],
            font_size=9.0,
            font_name="Helvetica",
        ),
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

    return DocumentArtifact(
        source_path="/tmp/footnote.pdf",
        source_filename="footnote.pdf",
        source_sha256=SOURCE_SHA,
        page_count=1,
        pages=(
            PageArtifact(
                pdf_page=1,
                printed_page="8",
                blocks=blocks,
                tables=(table,),
                extraction_status=ExtractionStatus.TEXT,
            ),
        ),
        complete=True,
    )
