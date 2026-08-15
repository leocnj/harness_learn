from __future__ import annotations

import pytest

from benefits_compare.contracts import CandidateFinding, ChangeType, Materiality
from benefits_compare.rubric import baseline_materiality


def candidate(*tags: str, old_value: str | None = "$100", new_value: str | None = "$90"):
    return CandidateFinding(
        finding_id="finding-1",
        benefit_category="coverage",
        secondary_tags=tags,
        change_type=ChangeType.TEXT_CHANGED,
        old_value=old_value,
        new_value=new_value,
        old_evidence_ids=("old",),
        new_evidence_ids=("new",),
        affected_population="employee only",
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
