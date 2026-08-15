from __future__ import annotations

from benefits_compare.align import align_inventories
from benefits_compare.contracts import (
    AlignmentStatus,
    BenefitFact,
    BenefitSection,
    ChangeType,
    DocumentArtifact,
    DocumentInventory,
    EvidenceRef,
    ExtractionStatus,
    Materiality,
    PageArtifact,
    SectionAlignment,
    TableArtifact,
    TableContext,
    TextBlock,
)
from benefits_compare.diff import _evidence_location_signature, detect_changes
from benefits_compare.inventory import build_inventory
from benefits_compare.rubric import baseline_materiality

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
    assert candidate.change_type is ChangeType.NUMERIC_CHANGED
    assert "entity-diff" not in candidate.detector_sources
    assert "network" not in candidate.secondary_tags


def test_negation_change_is_emitted() -> None:
    old, new, alignments = detect_text_change("referral is not required", "referral is required")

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


def test_inventory_generated_plan_context_does_not_make_numeric_change_an_entity() -> None:
    old = build_inventory(inventory_generated_artifact("old.pdf", "a" * 64, "$606"))
    new = build_inventory(inventory_generated_artifact("new.pdf", "b" * 64, "$611"))
    alignments = align_inventories(old, new)

    [candidate] = detect_changes(old, new, alignments)

    assert old.facts[0].context == (
        "plan=PPO 1250 | provision=premium | network=in-network | population=family"
    )
    assert candidate.change_type is ChangeType.NUMERIC_CHANGED
    assert "entity-diff" not in candidate.detector_sources


def test_context_only_population_change_emits_safe_typed_candidate() -> None:
    old, new, alignments = paired_facts(
        (("Premium", "$606", "currency"),),
        (("Premium", "$606", "currency"),),
        context="plan=PPO 1250 | provision=premium | network=in-network | population=employee only",
        new_context="plan=PPO 1250 | provision=premium | network=in-network | population=family",
    )

    [candidate] = detect_changes(old, new, alignments)

    assert candidate.change_type is ChangeType.TEXT_CHANGED
    assert candidate.old_value == candidate.new_value == "$606"
    assert "old: " in candidate.affected_population
    assert "new: " in candidate.affected_population
    assert "context-diff" in candidate.detector_sources


def test_context_only_plan_change_emits_plan_context_metadata() -> None:
    old, new, alignments = paired_facts(
        (("Premium", "$606", "currency"),),
        (("Premium", "$606", "currency"),),
        context="plan=PPO 1250 | provision=premium | network=in-network | population=family",
        new_context="plan=HDHP 3000 | provision=premium | network=in-network | population=family",
    )

    [candidate] = detect_changes(old, new, alignments)

    assert candidate.change_type is ChangeType.TEXT_CHANGED
    assert "plan_changed" in candidate.secondary_tags


def test_incomplete_coverage_suppresses_fact_and_section_absence_candidates() -> None:
    old, new, alignments = paired_facts(
        (("Outpatient surgery", "covered", "text"),),
        (),
        old_complete=False,
    )
    assert detect_changes(old, new, alignments) == []

    old, new, alignments = detect_added_section("Carrum Health", old_complete=False)
    assert detect_changes(old, new, alignments) == []

    old, new, alignments = detect_added_section("Carrum Health", new_complete=False)
    assert detect_changes(old, new, alignments) == []


def test_incomplete_coverage_marks_non_absence_fact_change_without_search_evidence() -> None:
    old, new, alignments = detect_fixture_change("$606", "$611", old_complete=False)

    [candidate] = detect_changes(old, new, alignments)

    assert candidate.change_type is ChangeType.NUMERIC_CHANGED
    assert "absence-search" not in candidate.detector_sources
    assert "coverage-incomplete" in candidate.detector_sources


def test_fact_removal_fails_closed_for_unknown_or_missing_evidence_ids() -> None:
    old, new, alignments = paired_facts(
        (("Outpatient surgery", "covered", "text"),),
        (),
        old_evidence=(),
    )
    assert detect_changes(old, new, alignments) == []

    old, new, alignments = paired_facts(
        (("Outpatient surgery", "covered", "text"),),
        (),
        old_evidence=(),
        old_evidence_ids=(),
    )
    assert detect_changes(old, new, alignments) == []

    old, new, alignments = detect_added_section("Oshi Health", new_evidence=())
    assert detect_changes(old, new, alignments) == []

    old, new, alignments = paired_facts(
        (("Outpatient surgery", "covered", "text"),),
        (),
        old_evidence=(),
        old_evidence_ids=("unknown-evidence",),
    )
    assert detect_changes(old, new, alignments) == []


def test_valid_positive_evidence_ids_are_retained_and_resolve() -> None:
    old, new, alignments = detect_added_section("Oshi Health")

    [candidate] = detect_changes(old, new, alignments)

    assert candidate.new_evidence_ids
    assert set(candidate.new_evidence_ids) <= {item.evidence_id for item in new.evidence}


def test_plan_addition_and_removal_keep_explicit_section_metadata() -> None:
    old, new, alignments = section_change(
        added=True,
        heading="PPO Plan",
        category="coverage",
    )
    [added] = detect_changes(old, new, alignments)
    assert added.change_type is ChangeType.ADDED
    assert "plan_added" in added.secondary_tags
    assert "absence-search" in added.detector_sources

    old, new, alignments = section_change(
        added=False,
        heading="PPO Plan",
        category="coverage",
    )
    [removed] = detect_changes(old, new, alignments)
    assert removed.change_type is ChangeType.REMOVED
    assert "coverage_removed" in removed.secondary_tags
    assert "plan_removed" in removed.secondary_tags
    assert baseline_materiality(removed) is Materiality.CRITICAL


def test_context_collision_prefers_full_context_dimensions() -> None:
    old, new, alignments = contextual_facts(
        (
            ("Premium", "$606", "currency", "plan=PPO | population=family"),
            ("Premium", "$700", "currency", "plan=HDHP | population=family"),
        ),
        (
            ("Premium", "$611", "currency", "plan=PPO | population=family"),
            ("Premium", "$710", "currency", "plan=HDHP | population=family"),
        ),
    )

    candidates = detect_changes(old, new, alignments)

    assert {(item.affected_population, item.old_value, item.new_value) for item in candidates} == {
        ("plan=PPO | population=family", "$606", "$611"),
        ("plan=HDHP | population=family", "$700", "$710"),
    }


def test_location_signature_keeps_source_page_printed_page_table_and_coordinates() -> None:
    fact = make_fact("old-medical", "Premium", "$606", "currency", evidence_id="table-cell")
    evidence = EvidenceRef(
        evidence_id="table-cell",
        source_filename="old.pdf",
        source_sha256=SOURCE_SHA,
        pdf_page=7,
        printed_page="B",
        section_path=("Medical Benefits",),
        excerpt="$606",
        extraction_method="table-cell",
        table_context=TableContext(
            table_id="table-1",
            row_index=3,
            column_index=4,
            row_labels=("Premium",),
            column_labels=("PPO",),
        ),
    )

    signature = _evidence_location_signature(fact, {evidence.evidence_id: evidence})[0]

    assert {"old.pdf", SOURCE_SHA, "7", "B", "table-1", "3", "4"} <= set(signature)


def test_detection_is_stable_and_ignores_order_of_input_facts() -> None:
    old, new, alignments = paired_facts(
        (("Premium", "$606", "currency"), ("Deductible", "$500", "currency")),
        (("Premium", "$611", "currency"), ("Deductible", "$600", "currency")),
    )

    first = detect_changes(old, new, alignments)
    reordered_old = old.model_copy(update={"facts": tuple(reversed(old.facts))})
    reordered_new = new.model_copy(update={"facts": tuple(reversed(new.facts))})
    second = detect_changes(reordered_old, reordered_new, tuple(reversed(alignments)))

    assert first == second
    assert [candidate.finding_id for candidate in first] == sorted(
        candidate.finding_id for candidate in first
    )


def test_detection_is_stable_when_alignments_are_reordered() -> None:
    old, new, alignments = two_section_facts()

    first = detect_changes(old, new, alignments)
    second = detect_changes(old, new, tuple(reversed(alignments)))

    assert first == second


def detect_fixture_change(old_value: str, new_value: str, *, old_complete=True, new_complete=True):
    return paired_facts(
        (("Premium", old_value, "currency"),),
        (("Premium", new_value, "currency"),),
        context="full-time, salary < $50k, family, PPO 1250",
        old_complete=old_complete,
        new_complete=new_complete,
    )


def detect_text_change(old_value: str, new_value: str):
    return paired_facts(
        (("Referral", old_value, "text"),),
        (("Referral", new_value, "text"),),
    )


def detect_added_section(name: str, *, old_complete=True, new_complete=True, new_evidence=None):
    old = make_inventory("old.pdf", (), complete=old_complete)
    new = make_inventory(
        "new.pdf",
        (make_section("new-oshi", "Care Navigation", category="coverage", entities=(name,)),),
        facts=(make_fact("new-oshi", "Vendor", name, "vendor", evidence_id="new-oshi"),),
        complete=new_complete,
        evidence=new_evidence,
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


def inventory_generated_artifact(filename, source_sha, premium):
    return DocumentArtifact(
        source_path=f"/tmp/{filename}",
        source_filename=filename,
        source_sha256=source_sha,
        page_count=1,
        pages=(
            PageArtifact(
                pdf_page=1,
                printed_page="1",
                blocks=(
                    TextBlock(
                        block_id=f"{source_sha}:heading",
                        pdf_page=1,
                        bbox=(72.0, 72.0, 300.0, 90.0),
                        text="Medical Benefits",
                        font_size=16.0,
                        font_name="Helvetica-Bold",
                    ),
                ),
                tables=(
                    TableArtifact(
                        table_id=f"{source_sha}:medical",
                        pdf_page=1,
                        bbox=None,
                        rows=(
                            ("Provision", "PPO 1250 In-Network Family"),
                            ("Premium", premium),
                        ),
                    ),
                ),
                extraction_status=ExtractionStatus.TEXT,
            ),
        ),
        complete=True,
    )


def renumbered_equal_footnotes():
    old, new, alignments = paired_facts(
        (
            (
                "Deductible",
                "$500",
                "currency",
                ("footnote:embedded plans are subject to the deductible",),
            ),
        ),
        (
            (
                "Deductible",
                "$500",
                "currency",
                ("footnote:embedded plans are subject to the deductible",),
            ),
        ),
        raw_values=("$500 [1]", "$500 [2]"),
    )
    return old, new, alignments


def paired_facts(
    old_specs,
    new_specs,
    *,
    context="employee only, PPO",
    new_context=None,
    raw_values=None,
    old_complete=True,
    new_complete=True,
    old_evidence=None,
    new_evidence=None,
    old_evidence_ids=None,
):
    return _paired_facts(
        old_specs,
        new_specs,
        context=context,
        new_context=new_context,
        raw_values=raw_values,
        old_complete=old_complete,
        new_complete=new_complete,
        old_evidence=old_evidence,
        new_evidence=new_evidence,
        old_evidence_ids=old_evidence_ids,
    )


def _paired_facts(
    old_specs,
    new_specs,
    *,
    context="employee only, PPO",
    new_context=None,
    raw_values=None,
    old_complete=True,
    new_complete=True,
    old_evidence=None,
    new_evidence=None,
    old_evidence_ids=None,
):
    old_sections = (make_section("old-medical", "Medical Benefits"),) if old_specs else ()
    new_sections = (make_section("new-medical", "Medical Benefits"),) if new_specs else ()
    old_context = context
    new_context = context if new_context is None else new_context
    old = make_inventory(
        "old.pdf",
        old_sections,
        complete=old_complete,
        evidence=old_evidence,
        facts=tuple(
            make_fact(
                "old-medical",
                label,
                value,
                value_type,
                context=_fixture_context(old_context, label),
                qualifiers=(qualifiers[0] if qualifiers else ()),
                evidence_id=f"old-{index}",
                raw_value=(raw_values[0] if raw_values else value),
                evidence_ids=old_evidence_ids,
            )
            for index, spec in enumerate(old_specs, start=1)
            for label, value, value_type, *qualifiers in (spec,)
        ),
    )
    new = make_inventory(
        "new.pdf",
        new_sections,
        complete=new_complete,
        evidence=new_evidence,
        facts=tuple(
            make_fact(
                "new-medical",
                label,
                value,
                value_type,
                context=_fixture_context(new_context, label),
                qualifiers=(qualifiers[0] if qualifiers else ()),
                evidence_id=f"new-{index}",
                raw_value=(raw_values[1] if raw_values else value),
            )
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
            status=AlignmentStatus.MATCHED
            if old_specs and new_specs
            else (AlignmentStatus.OLD_ONLY if old_specs else AlignmentStatus.NEW_ONLY),
            absence_search_terms=("document-wide",),
        ),
    )
    return old, new, alignments


def contextual_facts(old_specs, new_specs):
    return _paired_contextual_facts(old_specs, new_specs)


def _paired_contextual_facts(old_specs, new_specs):
    old_sections = (make_section("old-medical", "Medical Benefits"),)
    new_sections = (make_section("new-medical", "Medical Benefits"),)
    old_facts = tuple(
        make_fact(
            "old-medical", label, value, value_type, context=context, evidence_id=f"old-{index}"
        )
        for index, (label, value, value_type, context) in enumerate(old_specs, start=1)
    )
    new_facts = tuple(
        make_fact(
            "new-medical", label, value, value_type, context=context, evidence_id=f"new-{index}"
        )
        for index, (label, value, value_type, context) in enumerate(new_specs, start=1)
    )
    old = make_inventory("old.pdf", old_sections, facts=old_facts)
    new = make_inventory("new.pdf", new_sections, facts=new_facts)
    return (
        old,
        new,
        (
            SectionAlignment(
                alignment_id="align:old-medical:new-medical",
                old_section_id="old-medical",
                new_section_id="new-medical",
                score=1.0,
                status=AlignmentStatus.MATCHED,
            ),
        ),
    )


def two_section_facts():
    old_sections = (
        make_section("old-a", "Medical Benefits"),
        make_section("old-b", "Funding Benefits", category="funding"),
    )
    new_sections = (
        make_section("new-a", "Medical Benefits"),
        make_section("new-b", "Funding Benefits", category="funding"),
    )
    old_facts = (
        make_fact(
            "old-a",
            "Premium",
            "$606",
            "currency",
            context="plan=PPO | population=family",
            evidence_id="old-a-fact",
        ),
        make_fact(
            "old-b",
            "HSA limit",
            "$3,000",
            "currency",
            context="plan=PPO | population=family",
            evidence_id="old-b-fact",
        ),
    )
    new_facts = (
        make_fact(
            "new-a",
            "Premium",
            "$611",
            "currency",
            context="plan=PPO | population=family",
            evidence_id="new-a-fact",
        ),
        make_fact(
            "new-b",
            "HSA limit",
            "$3,400",
            "currency",
            context="plan=PPO | population=family",
            evidence_id="new-b-fact",
        ),
    )
    old = make_inventory("old.pdf", old_sections, facts=old_facts)
    new = make_inventory("new.pdf", new_sections, facts=new_facts)
    return (
        old,
        new,
        (
            SectionAlignment(
                alignment_id="align:old-a:new-a",
                old_section_id="old-a",
                new_section_id="new-a",
                score=1.0,
                status=AlignmentStatus.MATCHED,
            ),
            SectionAlignment(
                alignment_id="align:old-b:new-b",
                old_section_id="old-b",
                new_section_id="new-b",
                score=1.0,
                status=AlignmentStatus.MATCHED,
            ),
        ),
    )


def section_change(*, added, heading, category):
    section = make_section("new-plan" if added else "old-plan", heading, category=category)
    fact = make_fact(
        section.section_id, "Plan", "PPO", "vendor", evidence_id=f"{section.section_id}-fact"
    )
    if added:
        old = make_inventory("old.pdf", ())
        new = make_inventory("new.pdf", (section,), facts=(fact,))
        alignment = SectionAlignment(
            alignment_id="align:none:new-plan",
            old_section_id=None,
            new_section_id="new-plan",
            score=0.0,
            status=AlignmentStatus.NEW_ONLY,
            absence_search_terms=(heading,),
        )
    else:
        old = make_inventory("old.pdf", (section,), facts=(fact,))
        new = make_inventory("new.pdf", ())
        alignment = SectionAlignment(
            alignment_id="align:old-plan:none",
            old_section_id="old-plan",
            new_section_id=None,
            score=0.0,
            status=AlignmentStatus.OLD_ONLY,
            absence_search_terms=(heading,),
        )
    return old, new, (alignment,)


def _fixture_context(context, label):
    return context if context != "employee only, PPO" else f"{context} | provision={label.lower()}"


def make_inventory(filename, sections, *, facts=(), complete=True, evidence=None):
    section_by_id = {section.section_id: section for section in sections}
    fact_ids_by_section = {section_id: [] for section_id in section_by_id}
    for fact in facts:
        fact_ids_by_section.setdefault(fact.section_id, []).append(fact.fact_id)
    hydrated_sections = tuple(
        section.model_copy(
            update={"fact_ids": tuple(fact_ids_by_section.get(section.section_id, ()))}
        )
        for section in sections
    )
    source_sha = SOURCE_SHA if filename.startswith("old") else "b" * 64
    if evidence is None:
        evidence_by_id = {}
        for fact in facts:
            for evidence_id in fact.evidence_ids:
                evidence_by_id[evidence_id] = EvidenceRef(
                    evidence_id=evidence_id,
                    source_filename=filename,
                    source_sha256=source_sha,
                    pdf_page=1,
                    printed_page="1",
                    section_path=(fact.section_id,),
                    excerpt=fact.raw_value or fact.normalized_value or fact.label,
                    extraction_method="test",
                )
        evidence = tuple(evidence_by_id.values())
    return DocumentInventory(
        document=DocumentArtifact(
            source_path=filename,
            source_filename=filename,
            source_sha256=source_sha,
            page_count=1,
            pages=(
                PageArtifact(
                    pdf_page=1,
                    printed_page=None,
                    blocks=(),
                    tables=(),
                    extraction_status=ExtractionStatus.EMPTY,
                ),
            ),
            complete=complete,
        ),
        sections=hydrated_sections,
        facts=tuple(facts),
        evidence=tuple(evidence),
    )


def make_section(section_id, heading, *, category="coverage", entities=(), evidence_ids=()):
    return BenefitSection(
        section_id=section_id,
        heading=heading,
        category=category,
        parent_heading=None,
        page_start=1,
        page_end=1,
        fact_ids=(),
        evidence_ids=evidence_ids,
        entity_names=entities,
    )


def make_fact(
    section_id,
    label,
    value,
    value_type,
    *,
    context="employee only, PPO",
    qualifiers=(),
    evidence_id="ev-1",
    raw_value=None,
    evidence_ids=None,
):
    return BenefitFact(
        fact_id=evidence_id,
        section_id=section_id,
        label=label,
        raw_value=value if raw_value is None else raw_value,
        normalized_value=value,
        value_type=value_type,
        context=context,
        qualifiers=tuple(qualifiers),
        evidence_ids=(evidence_id,) if evidence_ids is None else tuple(evidence_ids),
    )
