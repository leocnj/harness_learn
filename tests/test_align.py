from __future__ import annotations

from collections import Counter

from benefits_compare.align import align_inventories
from benefits_compare.contracts import (
    AlignmentStatus,
    BenefitFact,
    BenefitSection,
    DocumentArtifact,
    DocumentInventory,
    ExtractionStatus,
    PageArtifact,
)

SOURCE_SHA = "b" * 64


def test_renamed_and_moved_sections_align_without_page_penalty() -> None:
    old = inventory(
        "old.pdf",
        section(
            "old-prescription",
            "Prescription Drug Coverage",
            page=9,
            facts=("MaxorPlus",),
            entities=("MaxorPlus",),
        ),
    )
    new = inventory(
        "new.pdf",
        section(
            "new-pharmacy",
            "Pharmacy Benefits",
            page=15,
            facts=("VytlOne", "pharmacy"),
            entities=("MaxorPlus",),
        ),
    )

    [match] = align_inventories(old, new)

    assert match.status is AlignmentStatus.MATCHED
    assert match.old_section_id == "old-prescription"
    assert match.new_section_id == "new-pharmacy"
    assert match.score >= 0.72


def test_ambiguous_top_candidates_are_not_forced_and_choose_stable_ids() -> None:
    old = inventory(
        "old.pdf",
        section(
            "old-eap",
            "Employee Assistance Program",
            page=4,
            category="coverage",
            facts=("counseling",),
            entities=("SupportCo",),
        ),
    )
    new = inventory(
        "new.pdf",
        section(
            "new-a",
            "Employee Assistance Program",
            page=10,
            category="coverage",
            facts=("counseling",),
            entities=("SupportCo",),
        ),
        section(
            "new-b",
            "Employee Assistance Program",
            page=12,
            category="coverage",
            facts=("counseling",),
            entities=("SupportCo",),
        ),
    )

    alignments = align_inventories(old, new)

    assert [(item.status, item.old_section_id, item.new_section_id) for item in alignments] == [
        (AlignmentStatus.AMBIGUOUS, "old-eap", "new-a"),
        (AlignmentStatus.NEW_ONLY, None, "new-b"),
    ]


def test_symmetric_two_by_two_ambiguity_survives_greedy_consumption() -> None:
    old = inventory(
        "old.pdf",
        section(
            "old-a",
            "Employee Assistance Program",
            page=4,
            facts=("counseling",),
            entities=("SupportCo",),
        ),
        section(
            "old-b",
            "Employee Assistance Program",
            page=5,
            facts=("counseling",),
            entities=("SupportCo",),
        ),
    )
    new = inventory(
        "new.pdf",
        section(
            "new-a",
            "Employee Assistance Program",
            page=10,
            facts=("counseling",),
            entities=("SupportCo",),
        ),
        section(
            "new-b",
            "Employee Assistance Program",
            page=11,
            facts=("counseling",),
            entities=("SupportCo",),
        ),
    )

    alignments = align_inventories(old, new)

    assert [(item.status, item.old_section_id, item.new_section_id) for item in alignments] == [
        (AlignmentStatus.AMBIGUOUS, "old-a", "new-a"),
        (AlignmentStatus.AMBIGUOUS, "old-b", "new-b"),
    ]


def test_new_side_ambiguity_survives_when_competing_old_candidate_is_consumed() -> None:
    old = inventory(
        "old.pdf",
        section(
            "old-a",
            "Counseling Specialty Support",
            page=4,
            facts=("Counseling",),
            entities=("SupportCo",),
        ),
        section(
            "old-b",
            "Counseling Support",
            page=5,
            facts=("Counseling",),
        ),
    )
    new = inventory(
        "new.pdf",
        section(
            "new-a",
            "Counseling Specialty Support",
            page=10,
            facts=("Counseling",),
            entities=("SupportCo",),
        ),
        section(
            "new-b",
            "Counseling Support",
            page=11,
            facts=("Counseling",),
            entities=("SupportCo",),
        ),
    )

    alignments = align_inventories(old, new)

    assert [(item.status, item.old_section_id, item.new_section_id) for item in alignments] == [
        (AlignmentStatus.MATCHED, "old-a", "new-a"),
        (AlignmentStatus.AMBIGUOUS, "old-b", "new-b"),
    ]


def test_missing_entities_and_nonoverlapping_fact_labels_do_not_inflate_scores() -> None:
    old = inventory(
        "old.pdf",
        section("old-medical", "Medical Benefits", page=2, facts=("Deductible",)),
    )
    new = inventory(
        "new.pdf",
        section("new-medical", "Medical Benefits", page=7, facts=("Outpatient Surgery",)),
    )

    alignments = align_inventories(old, new)

    assert [item.status for item in alignments] == [
        AlignmentStatus.OLD_ONLY,
        AlignmentStatus.NEW_ONLY,
    ]


def test_entity_and_fact_label_signals_can_push_renamed_sections_over_threshold() -> None:
    old = inventory(
        "old.pdf",
        section(
            "old-navigation",
            "Navigation Support",
            page=6,
            facts=("Specialty Gastroenterology",),
            entities=("Oshi Health",),
        ),
    )
    new = inventory(
        "new.pdf",
        section(
            "new-navigation",
            "Care Navigation",
            page=13,
            facts=("Specialty Gastroenterology",),
            entities=("Oshi Health",),
        ),
    )

    [match] = align_inventories(old, new)

    assert match.status is AlignmentStatus.MATCHED
    assert "entities=1.000" in match.signals
    assert "labels=1.000" in match.signals


def test_unmatched_sections_receive_one_disposition_each_with_absence_terms() -> None:
    old = inventory(
        "old.pdf",
        section(
            "old-dental",
            "Dental Benefits",
            page=3,
            category="coverage",
            facts=("orthodontia",),
            entities=("DentalCo",),
        ),
    )
    new = inventory(
        "new.pdf",
        section(
            "new-vision",
            "Vision Benefits",
            page=8,
            category="coverage",
            facts=("frames",),
            entities=("VisionCo",),
        ),
    )

    alignments = align_inventories(old, new)
    by_status = {item.status: item for item in alignments}

    assert {item.status for item in alignments} == {
        AlignmentStatus.OLD_ONLY,
        AlignmentStatus.NEW_ONLY,
    }
    assert by_status[AlignmentStatus.OLD_ONLY].old_section_id == "old-dental"
    assert by_status[AlignmentStatus.NEW_ONLY].new_section_id == "new-vision"
    assert by_status[AlignmentStatus.OLD_ONLY].absence_search_terms == (
        "Dental Benefits",
        "dental",
        "medical",
        "prescription",
        "pharmacy",
        "vision",
        "DentalCo",
        "orthodontia",
    )
    assert by_status[AlignmentStatus.NEW_ONLY].absence_search_terms == (
        "Vision Benefits",
        "vision",
        "medical",
        "prescription",
        "pharmacy",
        "dental",
        "VisionCo",
        "frames",
    )


def test_page_movement_does_not_reduce_identical_section_scores() -> None:
    old = inventory(
        "old.pdf",
        section(
            "old-medical", "Medical Benefits", page=2, facts=("deductible",), entities=("Aetna",)
        ),
    )
    near_new = inventory(
        "near.pdf",
        section(
            "new-medical-near",
            "Medical Benefits",
            page=3,
            facts=("deductible",),
            entities=("Aetna",),
        ),
    )
    far_new = inventory(
        "far.pdf",
        section(
            "new-medical-far",
            "Medical Benefits",
            page=20,
            facts=("deductible",),
            entities=("Aetna",),
        ),
    )

    [near_match] = align_inventories(old, near_new)
    [far_match] = align_inventories(old, far_new)

    assert near_match.status is AlignmentStatus.MATCHED
    assert far_match.status is AlignmentStatus.MATCHED
    assert far_match.score == near_match.score


def test_each_old_and_new_section_id_appears_exactly_once_across_alignments() -> None:
    old = inventory(
        "old.pdf",
        section(
            "old-medical", "Medical Benefits", page=2, facts=("Deductible",), entities=("Aetna",)
        ),
        section(
            "old-dental", "Dental Benefits", page=5, facts=("Orthodontia",), entities=("DentalCo",)
        ),
    )
    new = inventory(
        "new.pdf",
        section(
            "new-medical", "Medical Benefits", page=9, facts=("Deductible",), entities=("Aetna",)
        ),
        section(
            "new-vision", "Vision Benefits", page=11, facts=("Frames",), entities=("VisionCo",)
        ),
    )

    alignments = align_inventories(old, new)
    old_counts = Counter(
        item.old_section_id for item in alignments if item.old_section_id is not None
    )
    new_counts = Counter(
        item.new_section_id for item in alignments if item.new_section_id is not None
    )

    assert old_counts == Counter({"old-medical": 1, "old-dental": 1})
    assert new_counts == Counter({"new-medical": 1, "new-vision": 1})


def test_benefit_bearing_gaps_do_not_claim_complete_alignment_coverage() -> None:
    old = inventory(
        "old.pdf",
        section(
            "old-funding", "Commuter Reimbursement", page=5, category="funding", facts=("transit",)
        ),
    )
    new = inventory(
        "new.pdf",
        section("new-leave", "Paid Parental Leave", page=11, category="leave", facts=("bonding",)),
    )

    alignments = align_inventories(old, new)

    assert [item.status for item in alignments] == [
        AlignmentStatus.OLD_ONLY,
        AlignmentStatus.NEW_ONLY,
    ]
    assert not any(
        item.status in {AlignmentStatus.MATCHED, AlignmentStatus.AMBIGUOUS} for item in alignments
    )


def inventory(source_filename: str, *sections: BenefitSection) -> DocumentInventory:
    max_page = max(section.page_end for section in sections)
    section_facts: list[BenefitFact] = []
    hydrated_sections: list[BenefitSection] = []

    for current in sections:
        fact_ids: list[str] = []
        for index, label in enumerate(current.fact_ids, start=1):
            fact_id = f"{current.section_id}:fact:{index}"
            section_facts.append(
                BenefitFact(
                    fact_id=fact_id,
                    section_id=current.section_id,
                    label=label,
                    raw_value=label,
                    normalized_value=label.lower(),
                    value_type="text",
                    context=f"section={current.section_id}",
                    qualifiers=(),
                    evidence_ids=(),
                )
            )
            fact_ids.append(fact_id)

        hydrated_sections.append(
            BenefitSection(
                section_id=current.section_id,
                heading=current.heading,
                category=current.category,
                parent_heading=current.parent_heading,
                page_start=current.page_start,
                page_end=current.page_end,
                fact_ids=tuple(fact_ids),
                evidence_ids=current.evidence_ids,
                entity_names=current.entity_names,
            )
        )

    return DocumentInventory(
        document=document(source_filename, max_page),
        sections=tuple(hydrated_sections),
        facts=tuple(section_facts),
        evidence=(),
        warnings=(),
    )


def section(
    section_id: str,
    heading: str,
    *,
    page: int,
    category: str = "coverage",
    parent_heading: str | None = None,
    facts: tuple[str, ...] = (),
    entities: tuple[str, ...] = (),
) -> BenefitSection:
    return BenefitSection(
        section_id=section_id,
        heading=heading,
        category=category,
        parent_heading=parent_heading,
        page_start=page,
        page_end=page,
        fact_ids=facts,
        evidence_ids=(),
        entity_names=entities,
    )


def document(source_filename: str, page_count: int) -> DocumentArtifact:
    pages = tuple(
        PageArtifact(
            pdf_page=page_number,
            printed_page=None,
            blocks=(),
            tables=(),
            extraction_status=ExtractionStatus.EMPTY,
        )
        for page_number in range(1, page_count + 1)
    )
    return DocumentArtifact(
        source_path=f"/tmp/{source_filename}",
        source_filename=source_filename,
        source_sha256=SOURCE_SHA,
        page_count=page_count,
        pages=pages,
        complete=True,
        warnings=(),
    )
