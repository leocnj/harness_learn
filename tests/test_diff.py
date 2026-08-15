from __future__ import annotations

from benefits_compare.contracts import (
    AlignmentStatus,
    BenefitFact,
    BenefitSection,
    ChangeType,
    DocumentArtifact,
    DocumentInventory,
    ExtractionStatus,
    PageArtifact,
    SectionAlignment,
)
from benefits_compare.diff import detect_changes

SOURCE_SHA = "a" * 64


def test_premium_change_preserves_all_dimensions() -> None:
    old, new, alignments = detect_fixture_change("$606", "$611")

    [candidate] = detect_changes(old, new, alignments)

    assert candidate.change_type is ChangeType.NUMERIC_CHANGED
    assert candidate.old_value == "$606"
    assert candidate.new_value == "$611"
    assert candidate.affected_population == "full-time, salary < $50k, family, PPO 1250"
    assert candidate.old_evidence_ids == ("old-1",)
    assert candidate.new_evidence_ids == ("new-1",)


def test_negation_change_is_emitted() -> None:
    old, new, alignments = detect_text_change(
        "referral is not required", "referral is required"
    )

    [candidate] = detect_changes(old, new, alignments)

    assert candidate.change_type is ChangeType.QUALIFIER_CHANGED


def test_added_benefit_requires_positive_and_absence_evidence() -> None:
    old, new, alignments = detect_added_section("Oshi Health")

    [candidate] = detect_changes(old, new, alignments)

    assert candidate.change_type is ChangeType.ADDED
    assert candidate.new_evidence_ids == ("new-oshi",)
    assert "absence-search" in candidate.detector_sources
    assert "positive-evidence" in candidate.detector_sources


def test_footnote_number_swap_is_non_material() -> None:
    old, new, alignments = renumbered_equal_footnotes()

    assert detect_changes(old, new, alignments) == []


def test_currency_percentage_date_and_range_are_typed_numeric_changes() -> None:
    old, new, alignments = paired_facts(
        (
            ("Premium", "$606", "currency"),
            ("Coinsurance", "20 PERCENT", "percentage"),
            ("Effective date", "2025-01-01", "date"),
            ("Deductible", "$500 / $1,000", "currency_range"),
        ),
        (
            ("Premium", "$611", "currency"),
            ("Coinsurance", "25 PERCENT", "percentage"),
            ("Effective date", "2025-02-01", "date"),
            ("Deductible", "$600 / $1,200", "currency_range"),
        ),
    )

    candidates = detect_changes(old, new, alignments)

    assert len(candidates) == 4
    assert all(candidate.change_type is ChangeType.NUMERIC_CHANGED for candidate in candidates)


def test_modality_and_exception_changes_are_qualifier_changes() -> None:
    old, new, alignments = paired_facts(
        (
            ("Referral", "covered", "text", ("modality:may",)),
            ("Coverage", "covered", "text", ("except hsa plans",)),
        ),
        (
            ("Referral", "covered", "text", ("modality:must",)),
            ("Coverage", "covered", "text", ("except hra plans",)),
        ),
    )

    candidates = detect_changes(old, new, alignments)

    assert len(candidates) == 2
    assert all(candidate.change_type is ChangeType.QUALIFIER_CHANGED for candidate in candidates)


def test_vendor_and_network_renames_are_entity_changes() -> None:
    old, new, alignments = paired_facts(
        (("Administrator", "MaxorPlus", "vendor"), ("Network", "MaxorPlus", "vendor")),
        (("Administrator", "VytlOne", "vendor"), ("Network", "VytlOne", "vendor")),
    )

    candidates = detect_changes(old, new, alignments)

    assert len(candidates) == 2
    assert all(candidate.change_type is ChangeType.ENTITY_CHANGED for candidate in candidates)
    assert {tag for candidate in candidates for tag in candidate.secondary_tags} >= {
        "vendor_rename",
        "network",
    }


def test_removed_fact_requires_document_wide_absence_search() -> None:
    old, new, alignments = paired_facts(
        (("Outpatient surgery", "covered", "text"),),
        (),
    )

    [candidate] = detect_changes(old, new, alignments)

    assert candidate.change_type is ChangeType.REMOVED
    assert candidate.old_evidence_ids == ("old-1",)
    assert candidate.new_evidence_ids == ()
    assert "absence-search" in candidate.detector_sources


def test_detection_is_stable_and_ignores_order_of_input_facts() -> None:
    old, new, alignments = paired_facts(
        (("Premium", "$606", "currency"), ("Deductible", "$500", "currency")),
        (("Premium", "$611", "currency"), ("Deductible", "$600", "currency")),
    )

    first = detect_changes(old, new, alignments)
    second = detect_changes(old, new, alignments)

    assert first == second
    assert [candidate.finding_id for candidate in first] == sorted(
        candidate.finding_id for candidate in first
    )


def detect_fixture_change(old_value: str, new_value: str):
    return paired_facts(
        (("Premium", old_value, "currency"),),
        (("Premium", new_value, "currency"),),
        context="full-time, salary < $50k, family, PPO 1250",
    )


def detect_text_change(old_value: str, new_value: str):
    return paired_facts(
        (("Referral", old_value, "text"),),
        (("Referral", new_value, "text"),),
    )


def detect_added_section(name: str):
    old = make_inventory("old.pdf", ())
    new = make_inventory(
        "new.pdf",
        (make_section("new-oshi", "Care Navigation", category="coverage", entities=(name,)),),
        facts=(make_fact("new-oshi", "Vendor", name, "vendor", evidence_id="new-oshi"),),
    )
    alignments = (
        SectionAlignment(
            alignment_id="align:none:new-oshi",
            old_section_id=None,
            new_section_id="new-oshi",
            score=0.0,
            status=AlignmentStatus.NEW_ONLY,
            absence_search_terms=(name, "care navigation"),
        ),
    )
    return old, new, alignments


def renumbered_equal_footnotes():
    old, new, alignments = paired_facts(
        (("Deductible", "$500", "currency", ("footnote:embedded plans are subject to the deductible",)),),
        (("Deductible", "$500", "currency", ("footnote:embedded plans are subject to the deductible",)),),
        raw_values=("$500 [1]", "$500 [2]"),
    )
    return old, new, alignments


def paired_facts(old_specs, new_specs, *, context="employee only, PPO", raw_values=None):
    old_sections = (make_section("old-medical", "Medical Benefits"),) if old_specs else ()
    new_sections = (make_section("new-medical", "Medical Benefits"),) if new_specs else ()
    old = make_inventory(
        "old.pdf",
        old_sections,
        facts=tuple(
            make_fact("old-medical", label, value, value_type, context=(context if context != "employee only, PPO" else f"{context} | provision={label.lower()}"), qualifiers=(qualifiers[0] if qualifiers else ()), evidence_id=f"old-{index}", raw_value=(raw_values[0] if raw_values else value))
            for index, spec in enumerate(old_specs, start=1)
            for label, value, value_type, *qualifiers in (spec,)
        ),
    )
    new = make_inventory(
        "new.pdf",
        new_sections,
        facts=tuple(
            make_fact("new-medical", label, value, value_type, context=(context if context != "employee only, PPO" else f"{context} | provision={label.lower()}"), qualifiers=(qualifiers[0] if qualifiers else ()), evidence_id=f"new-{index}", raw_value=(raw_values[1] if raw_values else value))
            for index, spec in enumerate(new_specs, start=1)
            for label, value, value_type, *qualifiers in (spec,)
        ),
    )
    alignments = (
        SectionAlignment(
            alignment_id="align:old-medical:new-medical",
            old_section_id="old-medical" if old_specs else None,
            new_section_id="new-medical" if new_specs else None,
            score=1.0,
            status=AlignmentStatus.MATCHED if old_specs and new_specs else (AlignmentStatus.OLD_ONLY if old_specs else AlignmentStatus.NEW_ONLY),
            absence_search_terms=("document-wide",),
        ),
    )
    return old, new, alignments


def make_inventory(filename, sections, *, facts=()):
    section_by_id = {section.section_id: section for section in sections}
    fact_ids_by_section = {section_id: [] for section_id in section_by_id}
    for fact in facts:
        fact_ids_by_section.setdefault(fact.section_id, []).append(fact.fact_id)
    hydrated_sections = tuple(
        section.model_copy(update={"fact_ids": tuple(fact_ids_by_section.get(section.section_id, ()))})
        for section in sections
    )
    return DocumentInventory(
        document=DocumentArtifact(
            source_path=filename,
            source_filename=filename,
            source_sha256=SOURCE_SHA,
            page_count=1,
            pages=(PageArtifact(pdf_page=1, printed_page=None, blocks=(), tables=(), extraction_status=ExtractionStatus.EMPTY),),
            complete=True,
        ),
        sections=hydrated_sections,
        facts=tuple(facts),
        evidence=(),
    )


def make_section(section_id, heading, *, category="coverage", entities=()):
    return BenefitSection(
        section_id=section_id,
        heading=heading,
        category=category,
        parent_heading=None,
        page_start=1,
        page_end=1,
        fact_ids=(),
        evidence_ids=(),
        entity_names=entities,
    )


def make_fact(section_id, label, value, value_type, *, context="employee only, PPO", qualifiers=(), evidence_id="ev-1", raw_value=None):
    return BenefitFact(
        fact_id=evidence_id,
        section_id=section_id,
        label=label,
        raw_value=value if raw_value is None else raw_value,
        normalized_value=value,
        value_type=value_type,
        context=context,
        qualifiers=tuple(qualifiers),
        evidence_ids=(evidence_id,),
    )
