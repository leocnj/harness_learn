from __future__ import annotations

from benefits_compare.contracts import (
    AssessedFinding,
    AssessmentBatch,
    BenefitFact,
    BenefitSection,
    ChangeType,
    DocumentArtifact,
    DocumentInventory,
    EvidenceRef,
    EvidenceStatus,
    ExtractionStatus,
    Materiality,
    PacketResult,
    PageArtifact,
    ReviewStatus,
    TableContext,
)
from benefits_compare.verify import verify_findings

OLD_SHA = "a" * 64
NEW_SHA = "b" * 64


def test_unsupported_high_finding_is_rejected() -> None:
    old, new = paired_inventory(old_excerpt="$500", new_excerpt="$600")
    finding = assessed_finding(
        finding_id="finding-premium",
        old_value="$500",
        new_value="$999",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == ()
    assert result.issues[0].code == "unsupported_new_value"
    assert result.complete is False


def test_exact_and_normalized_evidence_support_retains_finding() -> None:
    old, new = paired_inventory(old_excerpt="$500", new_excerpt="$600")
    finding = assessed_finding(
        finding_id="finding-premium",
        old_value="$500.00",
        new_value="$600.00",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == (finding,)
    assert result.issues == ()
    assert result.complete is True


def test_complete_coverage_ledger_accounts_for_comparison_scope() -> None:
    old, new = paired_inventory(old_excerpt="$500", new_excerpt="$600")
    finding = assessed_finding(
        finding_id="finding-premium",
        old_value="$500",
        new_value="$600",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.coverage.source_pages == (1,)
    assert result.coverage.processed_pages == (1,)
    assert result.coverage.section_ids == ("new-medical", "old-medical")
    assert result.coverage.aligned_section_ids == ("new-medical", "old-medical")
    assert len(result.coverage.candidate_ids) == 1
    assert result.coverage.assessed_candidate_ids == result.coverage.candidate_ids
    assert result.coverage.packet_ids == ("packet-medical-1",)
    assert result.coverage.failed_packet_ids == ()


def test_added_finding_requires_new_evidence() -> None:
    old, new = paired_inventory(old_excerpt="", new_excerpt="covered")
    finding = assessed_finding(
        finding_id="finding-added",
        old_value=None,
        new_value="covered",
        old_evidence_ids=(),
        new_evidence_ids=(),
        change_type=ChangeType.ADDED,
        detector_sources=("absence-search",),
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == ()
    assert result.issues[0].code == "missing_new_evidence"
    assert result.complete is False


def test_medium_support_failure_is_a_warning_but_finding_is_not_retained() -> None:
    old, new = paired_inventory(old_excerpt="$500", new_excerpt="$600")
    finding = assessed_finding(
        finding_id="finding-premium",
        old_value="$500",
        new_value="$999",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
        materiality=Materiality.MEDIUM,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == ()
    assert result.issues[0].severity is Materiality.MEDIUM
    assert result.complete is False


def test_negated_evidence_does_not_support_positive_claim() -> None:
    old, new = paired_inventory(old_excerpt="covered", new_excerpt="not covered")
    finding = assessed_finding(
        finding_id="finding-coverage",
        old_value="covered",
        new_value="covered",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == ()
    assert result.issues[0].code == "unsupported_new_value"


def test_normalized_numeric_support_preserves_integer_magnitude() -> None:
    old, new = paired_inventory(old_excerpt="$500", new_excerpt="$50")
    finding = assessed_finding(
        finding_id="finding-premium",
        old_value="$500",
        new_value="$500",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == ()
    assert result.issues[0].code == "unsupported_new_value"


def test_percent_claim_does_not_match_currency_evidence() -> None:
    old, new = paired_inventory(old_excerpt="$10", new_excerpt="$50")
    finding = assessed_finding(
        finding_id="finding-rate",
        old_value="$10",
        new_value="50%",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == ()
    assert result.issues[0].code == "unsupported_new_value"
    assert result.complete is False


def test_bare_numeric_claim_does_not_match_negated_currency_evidence() -> None:
    old, new = paired_inventory(old_excerpt="$10", new_excerpt="not $500")
    finding = assessed_finding(
        finding_id="finding-limit",
        old_value="$10",
        new_value="500",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == ()
    assert result.issues[0].code == "unsupported_new_value"
    assert result.complete is False


def test_bare_numeric_claim_does_not_use_currency_substring_match() -> None:
    old, new = paired_inventory(old_excerpt="$10", new_excerpt="limit is $500")
    finding = assessed_finding(
        finding_id="finding-limit",
        old_value="$10",
        new_value="500",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == ()
    assert result.issues[0].code == "unsupported_new_value"
    assert result.complete is False


def test_bare_numeric_claim_does_not_match_percent_unit() -> None:
    old, new = paired_inventory(old_excerpt="$10", new_excerpt="500%")
    finding = assessed_finding(
        finding_id="finding-rate",
        old_value="$10",
        new_value="500",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == ()
    assert result.issues[0].code == "unsupported_new_value"
    assert result.complete is False


def test_numeric_support_requires_compatible_qualifiers() -> None:
    old, new = paired_inventory(old_excerpt="$10", new_excerpt="$500 after deductible")
    finding = assessed_finding(
        finding_id="finding-deductible",
        old_value="$10",
        new_value="$500 before deductible",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == ()
    assert result.issues[0].code == "unsupported_new_value"
    assert result.complete is False


def test_numeric_support_rejects_incompatible_arbitrary_units() -> None:
    old, new = paired_inventory(old_excerpt="10 days", new_excerpt="40 hours")
    finding = assessed_finding(
        finding_id="finding-waiting-period",
        old_value="10 days",
        new_value="40 days",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == ()
    assert result.issues[0].code == "unsupported_new_value"
    assert result.complete is False


def test_numeric_support_rejects_incompatible_count_semantics() -> None:
    old, new = paired_inventory(old_excerpt="5 visits", new_excerpt="5 days")
    finding = assessed_finding(
        finding_id="finding-count",
        old_value="5 visits",
        new_value="5 visits",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == ()
    assert result.issues[0].code == "unsupported_new_value"
    assert result.complete is False


def test_numeric_support_rejects_incompatible_date_semantics() -> None:
    old, new = paired_inventory(
        old_excerpt="2025-01-01 plan year",
        new_excerpt="2025-01-01 calendar year",
    )
    finding = assessed_finding(
        finding_id="finding-effective-date",
        old_value="2025-01-01 plan year",
        new_value="2025-01-01 plan year",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == ()
    assert result.issues[0].code == "unsupported_new_value"
    assert result.complete is False


def test_partial_high_finding_is_not_retained_as_verified() -> None:
    old, new = paired_inventory(old_excerpt="$500", new_excerpt="$600")
    finding = assessed_finding(
        finding_id="finding-premium",
        old_value="$500",
        new_value="$600",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
        materiality=Materiality.HIGH,
    ).model_copy(update={"evidence_status": EvidenceStatus.PARTIAL})

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == ()
    assert result.issues[0].code == "partial_evidence"
    assert result.complete is False


def test_table_evidence_requires_full_context() -> None:
    old, new = paired_inventory(
        old_excerpt="$500",
        new_excerpt="$600",
        table_context=TableContext(
            table_id="medical-premium",
            row_index=1,
            column_index=1,
            row_labels=("Premium",),
            column_labels=("PPO In-Network",),
        ),
    )
    finding = assessed_finding(
        finding_id="finding-premium",
        old_value="$500",
        new_value="$600",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
        affected_population="full-time, salary < $50k, family, PPO 1250",
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == ()
    assert result.issues[0].code == "incomplete_table_context"


def test_table_evidence_requires_exact_salary_threshold_context() -> None:
    old, new = paired_inventory(
        old_excerpt="$500",
        new_excerpt="$600",
        table_context=TableContext(
            table_id="medical-premium",
            row_index=1,
            column_index=1,
            row_labels=("Premium",),
            column_labels=("Salary < $100k PPO In-Network",),
        ),
    )
    finding = assessed_finding(
        finding_id="finding-premium",
        old_value="$500",
        new_value="$600",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
        affected_population="salary < $50k, employee only",
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == ()
    assert result.issues[0].code == "incomplete_table_context"
    assert result.complete is False


def test_table_evidence_requires_exact_plan_tier_context() -> None:
    old, new = paired_inventory(
        old_excerpt="$500",
        new_excerpt="$600",
        table_context=TableContext(
            table_id="medical-premium",
            row_index=1,
            column_index=1,
            row_labels=("Premium",),
            column_labels=("PPO 1250 In-Network",),
        ),
    )
    finding = assessed_finding(
        finding_id="finding-plan",
        old_value="$500",
        new_value="$600",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
        affected_population="PPO 2250, in-network, employee only",
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == ()
    assert result.issues[0].code == "incomplete_table_context"
    assert result.complete is False


def test_table_evidence_requires_exact_network_context() -> None:
    old, new = paired_inventory(
        old_excerpt="$500",
        new_excerpt="$600",
        table_context=TableContext(
            table_id="medical-premium",
            row_index=1,
            column_index=1,
            row_labels=("Premium",),
            column_labels=("PPO 1250 Out-of-Network",),
        ),
    )
    finding = assessed_finding(
        finding_id="finding-network",
        old_value="$500",
        new_value="$600",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
        affected_population="PPO 1250, in-network, employee only",
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == ()
    assert result.issues[0].code == "incomplete_table_context"
    assert result.complete is False


def test_table_evidence_requires_exact_population_context() -> None:
    old, new = paired_inventory(
        old_excerpt="$500",
        new_excerpt="$600",
        table_context=TableContext(
            table_id="medical-premium",
            row_index=1,
            column_index=1,
            row_labels=("Premium",),
            column_labels=("PPO 1250 In-Network Family",),
        ),
    )
    finding = assessed_finding(
        finding_id="finding-population",
        old_value="$500",
        new_value="$600",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
        affected_population="PPO 1250, in-network, employee only",
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == ()
    assert result.issues[0].code == "incomplete_table_context"
    assert result.complete is False


def test_table_evidence_rejects_team_member_claim_for_spouse_population() -> None:
    old, new = paired_inventory(
        old_excerpt="$500",
        new_excerpt="$600",
        table_context=TableContext(
            table_id="medical-premium",
            row_index=1,
            column_index=1,
            row_labels=("Premium",),
            column_labels=("PPO 1250 In-Network Spouse Only",),
        ),
    )
    finding = assessed_finding(
        finding_id="finding-team-member",
        old_value="$500",
        new_value="$600",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
        affected_population="PPO 1250, in-network, team member only",
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == ()
    assert any(issue.code == "incomplete_table_context" for issue in result.issues)
    assert result.complete is False


def test_generic_hdhp_plan_label_uses_matching_fact_context() -> None:
    old, new = paired_inventory(
        old_excerpt="$500",
        new_excerpt="$600",
        table_context=TableContext(
            table_id="medical-premium",
            row_index=1,
            column_index=1,
            row_labels=("Premium",),
            column_labels=("HDHP In-Network Employee Only",),
        ),
    )
    context = "plan=HDHP 1500 | provision=premium | network=in-network | population=employee only"
    old = old.model_copy(update={"facts": (old.facts[0].model_copy(update={"context": context}),)})
    new = new.model_copy(update={"facts": (new.facts[0].model_copy(update={"context": context}),)})
    finding = assessed_finding(
        finding_id="finding-hdhp",
        old_value="$500",
        new_value="$600",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
        affected_population="HDHP 1500, in-network, employee only",
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == (finding,)
    assert result.issues == ()
    assert result.complete is True


def test_generic_hsa_plan_label_uses_matching_fact_context() -> None:
    old, new = paired_inventory(
        old_excerpt="$500",
        new_excerpt="$600",
        table_context=TableContext(
            table_id="medical-premium",
            row_index=1,
            column_index=1,
            row_labels=("Premium",),
            column_labels=("HSA In-Network Employee Only",),
        ),
    )
    context = "plan=HSA 1500 | provision=premium | network=in-network | population=employee only"
    old = old.model_copy(update={"facts": (old.facts[0].model_copy(update={"context": context}),)})
    new = new.model_copy(update={"facts": (new.facts[0].model_copy(update={"context": context}),)})
    finding = assessed_finding(
        finding_id="finding-hsa",
        old_value="$500",
        new_value="$600",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
        affected_population="HSA 1500, in-network, employee only",
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == (finding,)
    assert result.issues == ()
    assert result.complete is True


def test_generic_plan_value_mismatch_is_rejected() -> None:
    old, new = paired_inventory(
        old_excerpt="$500",
        new_excerpt="$600",
        table_context=TableContext(
            table_id="medical-premium",
            row_index=1,
            column_index=1,
            row_labels=("Premium",),
            column_labels=("HDHP In-Network Employee Only",),
        ),
    )
    context = "plan=HDHP 1500 | provision=premium | network=in-network | population=employee only"
    old = old.model_copy(update={"facts": (old.facts[0].model_copy(update={"context": context}),)})
    new = new.model_copy(update={"facts": (new.facts[0].model_copy(update={"context": context}),)})
    finding = assessed_finding(
        finding_id="finding-hdhp-mismatch",
        old_value="$500",
        new_value="$600",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
        affected_population="HDHP 2250, in-network, employee only",
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == ()
    assert any(issue.code == "incomplete_table_context" for issue in result.issues)
    assert result.complete is False


def test_table_fact_cannot_be_supported_by_shared_footnote_alone() -> None:
    table_context = TableContext(
        table_id="medical-premium",
        row_index=1,
        column_index=1,
        row_labels=("Premium",),
        column_labels=("PPO 1250 In-Network Employee Only",),
    )
    old, new = paired_inventory(
        old_excerpt="$500",
        new_excerpt="$600",
        table_context=table_context,
    )
    old_footnote = evidence("old-footnote", OLD_SHA, "[1] after deductible", None)
    new_footnote = evidence("new-footnote", NEW_SHA, "[1] after deductible", None)
    old = old.model_copy(
        update={
            "facts": (
                old.facts[0].model_copy(update={"evidence_ids": ("old-cell", "old-footnote")}),
            ),
            "evidence": (*old.evidence, old_footnote),
        }
    )
    new = new.model_copy(
        update={
            "facts": (
                new.facts[0].model_copy(update={"evidence_ids": ("new-cell", "new-footnote")}),
            ),
            "evidence": (*new.evidence, new_footnote),
        }
    )
    finding = assessed_finding(
        finding_id="finding-footnote-only",
        old_value="$500",
        new_value="$600",
        old_evidence_ids=("old-footnote",),
        new_evidence_ids=("new-footnote",),
        affected_population="PPO 1250, in-network, employee only",
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == ()
    assert any(issue.code == "unsupported_old_value" for issue in result.issues)
    assert any(issue.code == "unsupported_new_value" for issue in result.issues)
    assert result.complete is False


def test_failed_packet_forces_incomplete() -> None:
    old, new = paired_inventory(old_excerpt="$500", new_excerpt="$600")
    result = verify_findings(
        old,
        new,
        batch_for(
            assessed_finding(
                finding_id="finding-premium",
                old_value="$500",
                new_value="$600",
                old_evidence_ids=("old-cell",),
                new_evidence_ids=("new-cell",),
            ),
            packet_id="packet-medical-2",
            packet_complete=False,
        ),
    )

    assert result.complete is False
    assert result.coverage.failed_packet_ids == ("packet-medical-2",)


def test_removal_requires_document_wide_absence_search() -> None:
    old, new = paired_inventory(old_excerpt="covered", new_excerpt="")
    finding = assessed_finding(
        finding_id="finding-removed",
        old_value="covered",
        new_value=None,
        old_evidence_ids=("old-cell",),
        new_evidence_ids=(),
        change_type=ChangeType.REMOVED,
        detector_sources=("fact-diff",),
        materiality=Materiality.CRITICAL,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == ()
    assert result.issues[0].code == "missing_absence_search"
    assert result.complete is False


def test_forged_absence_search_marker_is_not_sufficient() -> None:
    old, new = paired_inventory(old_excerpt="covered", new_excerpt="")
    finding = assessed_finding(
        finding_id="finding-removed",
        old_value="covered",
        new_value=None,
        old_evidence_ids=("old-cell",),
        new_evidence_ids=(),
        change_type=ChangeType.REMOVED,
        detector_sources=("absence-search", "fact-diff"),
        materiality=Materiality.CRITICAL,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == ()
    assert result.issues[0].code == "missing_absence_search"
    assert result.complete is False


def test_recomputed_absence_provenance_retains_removal() -> None:
    old, new = paired_inventory(old_excerpt="covered", new_excerpt="covered")
    old = old.model_copy(
        update={
            "sections": (old.sections[0].model_copy(update={"entity_names": ("medical",)}),),
        }
    )
    new = new.model_copy(
        update={
            "sections": (
                new.sections[0].model_copy(
                    update={
                        "entity_names": ("medical",),
                        "fact_ids": (),
                        "evidence_ids": ("new-cell",),
                    }
                ),
            ),
            "facts": (),
        }
    )
    finding = assessed_finding(
        finding_id="finding-removed",
        old_value="covered",
        new_value=None,
        old_evidence_ids=("old-cell",),
        new_evidence_ids=(),
        change_type=ChangeType.REMOVED,
        detector_sources=("fact-diff",),
        materiality=Materiality.CRITICAL,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == (finding,)
    assert result.issues == ()
    assert result.complete is True


def test_omitted_deterministic_candidate_forces_incomplete_and_is_ledgered() -> None:
    old, new = paired_two_fact_inventory()
    finding = assessed_finding(
        finding_id="finding-premium",
        old_value="$500",
        new_value="$600",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.complete is False
    assert len(result.coverage.candidate_ids) == 2
    assert (
        len(set(result.coverage.candidate_ids) - set(result.coverage.assessed_candidate_ids)) == 1
    )
    assert any(issue.code == "missing_candidate_coverage" for issue in result.issues)


def test_one_assessment_cannot_cover_two_distinct_candidates() -> None:
    old, new = paired_two_fact_inventory()
    finding = assessed_finding(
        finding_id="finding-collision",
        old_value="$500",
        new_value="$600",
        old_evidence_ids=("old-cell", "old-cell-2"),
        new_evidence_ids=("new-cell", "new-cell-2"),
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.complete is False
    assert len(result.coverage.candidate_ids) == 2
    assert len(result.coverage.assessed_candidate_ids) == 1
    assert any(issue.code == "missing_candidate_coverage" for issue in result.issues)


def test_mismatched_values_do_not_bind_same_structure_candidate() -> None:
    old, new = paired_inventory(
        old_excerpt="covered",
        new_excerpt="coverage expanded: covered",
    )
    finding = assessed_finding(
        finding_id="finding-mismatched-text",
        old_value="covered",
        new_value="covered",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
        change_type=ChangeType.TEXT_CHANGED,
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.complete is False
    assert result.coverage.assessed_candidate_ids == ()
    assert any(issue.code == "missing_candidate_coverage" for issue in result.issues)


def test_subset_of_candidate_evidence_can_cover_one_candidate() -> None:
    old, new = paired_subset_evidence_inventory()
    finding = assessed_finding(
        finding_id="finding-subset",
        old_value="$500",
        new_value="$600",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == (finding,)
    assert result.issues == ()
    assert result.coverage.assessed_candidate_ids == result.coverage.candidate_ids
    assert result.complete is True


def test_absence_provenance_requires_matching_benefit_category() -> None:
    old, new = paired_inventory(old_excerpt="covered", new_excerpt="covered")
    new = new.model_copy(
        update={
            "sections": (
                new.sections[0].model_copy(update={"fact_ids": (), "evidence_ids": ("new-cell",)}),
            ),
            "facts": (),
        }
    )
    finding = assessed_finding(
        finding_id="finding-removed",
        old_value="covered",
        new_value=None,
        old_evidence_ids=("old-cell",),
        new_evidence_ids=(),
        change_type=ChangeType.REMOVED,
        materiality=Materiality.CRITICAL,
    ).model_copy(update={"benefit_category": "funding"})

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == ()
    assert any(issue.code == "missing_absence_search" for issue in result.issues)
    assert result.complete is False


def test_absence_provenance_requires_matching_affected_population() -> None:
    old, new = paired_inventory(old_excerpt="covered", new_excerpt="covered")
    new = new.model_copy(
        update={
            "sections": (
                new.sections[0].model_copy(update={"fact_ids": (), "evidence_ids": ("new-cell",)}),
            ),
            "facts": (),
        }
    )
    finding = assessed_finding(
        finding_id="finding-removed",
        old_value="covered",
        new_value=None,
        old_evidence_ids=("old-cell",),
        new_evidence_ids=(),
        change_type=ChangeType.REMOVED,
        affected_population="spouse only",
        materiality=Materiality.CRITICAL,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.findings == ()
    assert any(issue.code == "missing_absence_search" for issue in result.issues)
    assert result.complete is False


def test_image_only_page_forces_incomplete() -> None:
    old, new = paired_inventory(old_excerpt="$500", new_excerpt="$600", old_image_only=True)
    finding = assessed_finding(
        finding_id="finding-premium",
        old_value="$500",
        new_value="$600",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.complete is False
    assert any(issue.code == "image_only_page" for issue in result.issues)


def test_ambiguous_benefit_alignment_forces_incomplete() -> None:
    old, new = paired_inventory(old_excerpt="$500", new_excerpt="$600", ambiguous=True)
    finding = assessed_finding(
        finding_id="finding-premium",
        old_value="$500",
        new_value="$600",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.complete is False
    assert any(issue.code == "unresolved_alignment" for issue in result.issues)


def test_unmatched_benefit_alignment_is_incomplete_even_when_candidate_touches_it() -> None:
    old, new = paired_inventory(old_excerpt="covered", new_excerpt="covered")
    new = new.model_copy(update={"sections": (), "facts": (), "evidence": ()})
    finding = assessed_finding(
        finding_id="finding-removed",
        old_value="covered",
        new_value=None,
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("unexpected-new-cell",),
        change_type=ChangeType.REMOVED,
        detector_sources=("fact-diff",),
        materiality=Materiality.HIGH,
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.complete is False
    assert any(issue.code == "unresolved_alignment" for issue in result.issues)


def test_empty_assessment_batch_is_incomplete_for_matched_benefit_sections() -> None:
    old, new = paired_inventory(old_excerpt="$500", new_excerpt="$600")

    result = verify_findings(old, new, empty_batch())

    assert result.complete is False
    assert any(issue.code == "missing_assessment_coverage" for issue in result.issues)


def test_complete_packet_with_no_findings_is_valid_no_change_comparison() -> None:
    old, new = paired_inventory(old_excerpt="$500", new_excerpt="$500")

    result = verify_findings(old, new, no_change_batch())

    assert result.findings == ()
    assert result.issues == ()
    assert result.complete is True


def test_complete_packet_warning_is_visible_without_forcing_incomplete() -> None:
    old, new = paired_inventory(old_excerpt="$500", new_excerpt="$500")
    batch = no_change_batch().model_copy(
        update={
            "packets": (
                no_change_batch()
                .packets[0]
                .model_copy(update={"warnings": ("schema_repair_attempted",)}),
            ),
        }
    )

    result = verify_findings(old, new, batch)

    assert result.complete is True
    assert any(
        issue.code == "packet_warning"
        and issue.severity is Materiality.LOW
        and issue.finding_id is None
        and "packet-medical-1" in issue.message
        and "schema_repair_attempted" in issue.message
        for issue in result.issues
    )


def test_empty_inventory_is_incomplete_without_inventory_coverage() -> None:
    old, new = paired_inventory(old_excerpt="$500", new_excerpt="$500")
    old = coverage_missing_inventory(old)
    new = coverage_missing_inventory(new)

    result = verify_findings(old, new, empty_batch())

    assert result.complete is False
    assert any(issue.code == "missing_inventory_coverage" for issue in result.issues)


def test_page_warning_is_reported_without_forcing_incomplete() -> None:
    old, new = paired_inventory(old_excerpt="$500", new_excerpt="$600")
    old = with_page_warning(old, "minor layout warning")
    finding = assessed_finding(
        finding_id="finding-page-warning",
        old_value="$500",
        new_value="$600",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.complete is True
    assert any(
        issue.code == "page_warning" and issue.severity is Materiality.LOW
        for issue in result.issues
    )


def test_empty_page_warning_forces_incomplete_coverage() -> None:
    old, new = paired_inventory(old_excerpt="$500", new_excerpt="$600")
    old = with_page_warning(old, "empty page", extraction_status=ExtractionStatus.EMPTY)
    finding = assessed_finding(
        finding_id="finding-empty-page",
        old_value="$500",
        new_value="$600",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.complete is False
    assert any(
        issue.code == "empty_page" and issue.severity is Materiality.CRITICAL
        for issue in result.issues
    )


def test_partial_page_extraction_forces_incomplete_coverage() -> None:
    old, new = paired_inventory(old_excerpt="$500", new_excerpt="$600")
    old = with_page_warning(
        old,
        "partial extraction",
        extraction_status=ExtractionStatus.PARTIAL,
    )
    finding = assessed_finding(
        finding_id="finding-partial-page",
        old_value="$500",
        new_value="$600",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.complete is False
    assert any(
        issue.code == "partial_page" and issue.severity is Materiality.CRITICAL
        for issue in result.issues
    )


def test_text_page_empty_table_cell_warning_is_nonblocking() -> None:
    old, new = paired_inventory(old_excerpt="$500", new_excerpt="$600")
    old = with_page_warning(old, "empty table cell")
    finding = assessed_finding(
        finding_id="finding-empty-cell-warning",
        old_value="$500",
        new_value="$600",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.complete is True
    assert any(
        issue.code == "page_warning" and issue.severity is Materiality.LOW
        for issue in result.issues
    )


def test_complete_artifact_benign_warning_is_nonblocking() -> None:
    old, new = paired_inventory(old_excerpt="$500", new_excerpt="$600")
    old = old.model_copy(
        update={
            "document": old.document.model_copy(update={"warnings": ("metadata note",)}),
        }
    )
    finding = assessed_finding(
        finding_id="finding-document-warning",
        old_value="$500",
        new_value="$600",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.complete is True
    assert any(
        issue.code == "document_warning" and issue.severity is Materiality.LOW
        for issue in result.issues
    )
    assert not any(issue.code == "incomplete_inventory" for issue in result.issues)


def test_incomplete_artifact_warning_remains_critical() -> None:
    old, new = paired_inventory(old_excerpt="$500", new_excerpt="$600")
    old = old.model_copy(
        update={
            "document": old.document.model_copy(
                update={"complete": False, "warnings": ("extraction failed",)}
            ),
        }
    )
    finding = assessed_finding(
        finding_id="finding-incomplete-artifact",
        old_value="$500",
        new_value="$600",
        old_evidence_ids=("old-cell",),
        new_evidence_ids=("new-cell",),
    )

    result = verify_findings(old, new, batch_for(finding))

    assert result.complete is False
    assert any(
        issue.code == "incomplete_inventory" and issue.severity is Materiality.CRITICAL
        for issue in result.issues
    )


def batch_for(
    finding: AssessedFinding,
    *,
    packet_id: str = "packet-medical-1",
    packet_complete: bool = True,
) -> AssessmentBatch:
    return AssessmentBatch(
        packets=(
            PacketResult(
                packet_id=packet_id,
                complete=packet_complete,
                findings=(finding,) if packet_complete else (),
                error_code=None if packet_complete else "packet_failed",
                session_id="session-1",
                stats={},
            ),
        ),
        findings=(finding,) if packet_complete else (),
        complete=packet_complete,
    )


def empty_batch() -> AssessmentBatch:
    return AssessmentBatch(packets=(), findings=(), complete=True)


def no_change_batch() -> AssessmentBatch:
    return AssessmentBatch(
        packets=(
            PacketResult(
                packet_id="packet-medical-1",
                complete=True,
                findings=(),
                error_code=None,
                session_id="session-1",
                stats={},
            ),
        ),
        findings=(),
        complete=True,
    )


def paired_two_fact_inventory() -> tuple[DocumentInventory, DocumentInventory]:
    old, new = paired_inventory(old_excerpt="$500", new_excerpt="$600")
    old_extra_evidence = evidence("old-cell-2", OLD_SHA, "$100", None)
    new_extra_evidence = evidence("new-cell-2", NEW_SHA, "$200", None)
    old_extra_fact = make_fact("old-fact-2", "Deductible", "$100", "old-medical", "old-cell-2")
    new_extra_fact = make_fact("new-fact-2", "Deductible", "$200", "new-medical", "new-cell-2")
    return (
        old.model_copy(
            update={
                "facts": (*old.facts, old_extra_fact),
                "evidence": (*old.evidence, old_extra_evidence),
            }
        ),
        new.model_copy(
            update={
                "facts": (*new.facts, new_extra_fact),
                "evidence": (*new.evidence, new_extra_evidence),
            }
        ),
    )


def paired_subset_evidence_inventory() -> tuple[DocumentInventory, DocumentInventory]:
    old, new = paired_inventory(old_excerpt="$500", new_excerpt="$600")
    old_shared = evidence("old-shared", OLD_SHA, "$500 premium", None)
    new_shared = evidence("new-shared", NEW_SHA, "$600 premium", None)
    old_fact = old.facts[0].model_copy(update={"evidence_ids": ("old-cell", "old-shared")})
    new_fact = new.facts[0].model_copy(update={"evidence_ids": ("new-cell", "new-shared")})
    return (
        old.model_copy(update={"facts": (old_fact,), "evidence": (*old.evidence, old_shared)}),
        new.model_copy(update={"facts": (new_fact,), "evidence": (*new.evidence, new_shared)}),
    )


def coverage_missing_inventory(inventory: DocumentInventory) -> DocumentInventory:
    return inventory.model_copy(
        update={
            "document": inventory.document.model_copy(
                update={"complete": False, "warnings": ("coverage missing",)}
            ),
            "sections": (),
            "facts": (),
            "evidence": (),
        }
    )


def with_page_warning(
    inventory: DocumentInventory,
    warning: str,
    *,
    extraction_status: ExtractionStatus | None = None,
) -> DocumentInventory:
    page = inventory.document.pages[0].model_copy(
        update={
            "warnings": (warning,),
            **({"extraction_status": extraction_status} if extraction_status is not None else {}),
        }
    )
    return inventory.model_copy(
        update={
            "document": inventory.document.model_copy(update={"pages": (page,)}),
        }
    )


def assessed_finding(
    *,
    finding_id: str,
    old_value: str | None,
    new_value: str | None,
    old_evidence_ids: tuple[str, ...],
    new_evidence_ids: tuple[str, ...],
    affected_population: str = "employee only",
    change_type: ChangeType = ChangeType.NUMERIC_CHANGED,
    detector_sources: tuple[str, ...] = ("fact-diff",),
    materiality: Materiality = Materiality.HIGH,
) -> AssessedFinding:
    return AssessedFinding(
        finding_id=finding_id,
        benefit_category="coverage",
        secondary_tags=("premium",),
        change_type=change_type,
        old_value=old_value,
        new_value=new_value,
        old_evidence_ids=old_evidence_ids,
        new_evidence_ids=new_evidence_ids,
        affected_population=affected_population,
        detector_sources=detector_sources,
        materiality=materiality,
        broker_impact="Review the reported benefit change.",
        confidence=0.9,
        evidence_status=EvidenceStatus.COMPLETE,
        review_status=ReviewStatus.PROVISIONAL_MACHINE_ASSISTED,
        model_packet_ids=("packet-medical-1",),
    )


def paired_inventory(
    *,
    old_excerpt: str,
    new_excerpt: str,
    table_context: TableContext | None = None,
    old_image_only: bool = False,
    ambiguous: bool = False,
) -> tuple[DocumentInventory, DocumentInventory]:
    old_evidence = evidence("old-cell", OLD_SHA, old_excerpt, table_context)
    new_evidence = evidence("new-cell", NEW_SHA, new_excerpt, table_context)
    old_section = make_section("old-medical", "Medical Benefits", ("old-cell",))
    new_section = make_section("new-medical", "Medical Benefits", ("new-cell",))
    old_fact = make_fact("old-fact", "Premium", old_excerpt, "old-medical", "old-cell")
    new_fact = make_fact("new-fact", "Premium", new_excerpt, "new-medical", "new-cell")
    old = make_inventory(
        "old.pdf",
        OLD_SHA,
        old_section,
        old_fact,
        old_evidence,
        image_only=old_image_only,
    )
    new = make_inventory("new.pdf", NEW_SHA, new_section, new_fact, new_evidence)
    if ambiguous:
        old = old.model_copy(
            update={"sections": (old.sections[0].model_copy(update={"heading": "Benefits"}),)}
        )
        alternate_section = make_section("new-alternate", "Benefits", ("new-alternate-cell",))
        alternate_fact = make_fact(
            "new-alternate-fact",
            "Premium",
            new_excerpt,
            "new-alternate",
            "new-alternate-cell",
        )
        new = new.model_copy(
            update={
                "sections": (
                    new.sections[0].model_copy(update={"heading": "Benefits"}),
                    alternate_section,
                ),
                "facts": (new.facts[0], alternate_fact),
                "evidence": (
                    new.evidence[0],
                    evidence("new-alternate-cell", NEW_SHA, new_excerpt, table_context),
                ),
            }
        )
    return old, new


def make_inventory(
    filename: str,
    source_sha: str,
    section: BenefitSection,
    fact: BenefitFact,
    evidence_ref: EvidenceRef,
    *,
    image_only: bool = False,
) -> DocumentInventory:
    page = PageArtifact(
        pdf_page=1,
        printed_page="1",
        blocks=(),
        tables=(),
        extraction_status=ExtractionStatus.IMAGE_ONLY if image_only else ExtractionStatus.TEXT,
    )
    document = DocumentArtifact(
        source_path=f"/tmp/{filename}",
        source_filename=filename,
        source_sha256=source_sha,
        page_count=1,
        pages=(page,),
        complete=not image_only,
    )
    return DocumentInventory(
        document=document,
        sections=(section,),
        facts=(fact,),
        evidence=(evidence_ref,),
    )


def make_section(section_id: str, heading: str, evidence_ids: tuple[str, ...]) -> BenefitSection:
    return BenefitSection(
        section_id=section_id,
        heading=heading,
        category="coverage",
        parent_heading=None,
        page_start=1,
        page_end=1,
        fact_ids=(f"{section_id}:fact",),
        evidence_ids=evidence_ids,
    )


def make_fact(
    fact_id: str,
    label: str,
    value: str,
    section_id: str,
    evidence_id: str,
) -> BenefitFact:
    return BenefitFact(
        fact_id=fact_id,
        section_id=section_id,
        label=label,
        raw_value=value,
        normalized_value=value,
        value_type="currency" if "$" in value else "text",
        context="plan=PPO 1250 | provision=premium | network=in-network | population=employee only",
        evidence_ids=(evidence_id,),
    )


def evidence(
    evidence_id: str,
    source_sha: str,
    excerpt: str,
    table_context: TableContext | None,
) -> EvidenceRef:
    return EvidenceRef(
        evidence_id=evidence_id,
        source_filename="old.pdf" if source_sha == OLD_SHA else "new.pdf",
        source_sha256=source_sha,
        pdf_page=1,
        printed_page="1",
        section_path=("Medical Benefits",),
        excerpt=excerpt or "context only",
        extraction_method="table-cell" if table_context is not None else "text-block",
        table_context=table_context,
    )
