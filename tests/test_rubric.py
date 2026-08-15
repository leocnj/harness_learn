from __future__ import annotations

import pytest

from benefits_compare.contracts import CandidateFinding, ChangeType, Materiality
from benefits_compare.rubric import baseline_materiality


def candidate(
    *tags: str,
    old_value: str | None = "$100",
    new_value: str | None = "$90",
    category: str = "coverage",
    population: str = "employee only",
    change_type: ChangeType = ChangeType.TEXT_CHANGED,
):
    return CandidateFinding(
        finding_id="finding-1",
        benefit_category=category,
        secondary_tags=tags,
        change_type=change_type,
        old_value=old_value,
        new_value=new_value,
        old_evidence_ids=("old",),
        new_evidence_ids=("new",),
        affected_population=population,
        detector_sources=("fact-diff",),
    )


@pytest.mark.parametrize(
    ("tag", "expected"),
    (
        ("coverage_removed", Materiality.CRITICAL),
        ("eligibility_loss", Materiality.CRITICAL),
        ("plan_removed", Materiality.CRITICAL),
        ("premium", Materiality.HIGH),
        ("deductible", Materiality.HIGH),
        ("coinsurance", Materiality.HIGH),
        ("oop_max", Materiality.HIGH),
        ("network", Materiality.HIGH),
        ("funding_reduction", Materiality.HIGH),
        ("contribution_limit", Materiality.MEDIUM),
        ("incentive", Materiality.MEDIUM),
        ("procedure", Materiality.MEDIUM),
        ("rollover", Materiality.MEDIUM),
        ("contact", Materiality.LOW),
        ("url", Materiality.LOW),
        ("vendor_rename", Materiality.LOW),
    ),
)
def test_baseline_materiality_applies_tag_floor(tag, expected) -> None:
    assert baseline_materiality(candidate(tag)) is expected


def test_baseline_materiality_does_not_lower_critical_floor_for_small_change() -> None:
    finding = candidate("coverage_removed", old_value="$1,000", new_value="$999")

    assert baseline_materiality(finding) is Materiality.CRITICAL


def test_baseline_materiality_defaults_to_low_for_unclassified_text() -> None:
    assert baseline_materiality(candidate()) is Materiality.LOW


def test_direction_and_benefit_category_raise_adverse_cost_and_funding_changes() -> None:
    employee_cost_increase = candidate(
        old_value="$100",
        new_value="$120",
        category="employee_cost",
        change_type=ChangeType.NUMERIC_CHANGED,
    )
    funding_reduction = candidate(
        old_value="$100",
        new_value="$80",
        category="employer_funding",
        change_type=ChangeType.NUMERIC_CHANGED,
    )
    funding_increase = candidate(
        old_value="10%",
        new_value="15%",
        category="employer_funding",
        change_type=ChangeType.NUMERIC_CHANGED,
    )

    assert baseline_materiality(employee_cost_increase) is Materiality.HIGH
    assert baseline_materiality(funding_reduction) is Materiality.HIGH
    assert baseline_materiality(funding_increase) is Materiality.MEDIUM


def test_broad_population_raises_small_adverse_change() -> None:
    narrow = candidate(
        old_value="$100",
        new_value="$99",
        category="employer_funding",
        population="employee only",
        change_type=ChangeType.NUMERIC_CHANGED,
    )
    broad = candidate(
        old_value="$100",
        new_value="$99",
        category="employer_funding",
        population="full-time, family",
        change_type=ChangeType.NUMERIC_CHANGED,
    )

    assert baseline_materiality(narrow) is Materiality.LOW
    assert baseline_materiality(broad) is Materiality.MEDIUM
