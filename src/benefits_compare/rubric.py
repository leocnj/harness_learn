from __future__ import annotations

import re
from dataclasses import dataclass

from benefits_compare.contracts import CandidateFinding, ChangeType, Materiality


@dataclass(frozen=True)
class Rule:
    tags: frozenset[str]
    floor: Materiality


RULES = (
    Rule(
        tags=frozenset({"coverage_removed", "eligibility_loss", "plan_removed"}),
        floor=Materiality.CRITICAL,
    ),
    Rule(
        tags=frozenset(
            {"premium", "deductible", "coinsurance", "oop_max", "network", "funding_reduction"}
        ),
        floor=Materiality.HIGH,
    ),
    Rule(
        tags=frozenset({"contribution_limit", "incentive", "procedure", "rollover"}),
        floor=Materiality.MEDIUM,
    ),
    Rule(tags=frozenset({"contact", "url", "vendor_rename"}), floor=Materiality.LOW),
)


_CURRENCY_PATTERN = re.compile(r"\$\s*[\d,]+(?:\.\d+)?")
_PERCENT_PATTERN = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_RANK = {
    Materiality.LOW: 0,
    Materiality.MEDIUM: 1,
    Materiality.HIGH: 2,
    Materiality.CRITICAL: 3,
}


def baseline_materiality(candidate: CandidateFinding) -> Materiality:
    """Return a deterministic lower bound for a candidate's review priority."""

    result = Materiality.LOW
    candidate_tags = set(candidate.secondary_tags)
    for rule in RULES:
        if candidate_tags.intersection(rule.tags):
            result = _higher(result, rule.floor)

    # Keep untagged numeric changes reviewable. These heuristics supplement, and never
    # override, the explicit floors above.
    if result is Materiality.LOW and candidate.change_type in {
        ChangeType.NUMERIC_CHANGED,
        ChangeType.QUALIFIER_CHANGED,
    }:
        delta = _relative_delta(candidate.old_value, candidate.new_value)
        absolute_delta = _absolute_delta(candidate.old_value, candidate.new_value)
        direction = _direction(candidate.old_value, candidate.new_value)
        category = _benefit_context(candidate.benefit_category)
        adverse_direction = (category == "employee_cost" and direction > 0) or (
            category == "employer_funding" and direction < 0
        )
        meaningful_change = delta >= 0.10 or absolute_delta >= 100
        if adverse_direction and meaningful_change:
            result = Materiality.HIGH
        elif (
            (adverse_direction and _broad_population(candidate.affected_population))
            or meaningful_change
            or _broad_population(candidate.affected_population)
        ):
            result = Materiality.MEDIUM

    if result is Materiality.LOW and candidate.change_type in {
        ChangeType.ADDED,
        ChangeType.REMOVED,
    }:
        result = Materiality.MEDIUM

    return result


def _higher(left: Materiality, right: Materiality) -> Materiality:
    return right if _RANK[right] > _RANK[left] else left


def _relative_delta(old_value: str | None, new_value: str | None) -> float:
    old_numbers = _numbers(old_value)
    new_numbers = _numbers(new_value)
    if not old_numbers or not new_numbers:
        return 0.0
    old_total = sum(old_numbers)
    new_total = sum(new_numbers)
    if old_total == 0:
        return 1.0 if new_total else 0.0
    return abs(new_total - old_total) / abs(old_total)


def _absolute_delta(old_value: str | None, new_value: str | None) -> float:
    old_numbers = _numbers(old_value)
    new_numbers = _numbers(new_value)
    if not old_numbers or not new_numbers:
        return 0.0
    return abs(sum(new_numbers) - sum(old_numbers))


def _direction(old_value: str | None, new_value: str | None) -> int:
    old_numbers = _numbers(old_value)
    new_numbers = _numbers(new_value)
    if not old_numbers or not new_numbers:
        return 0
    old_total = sum(old_numbers)
    new_total = sum(new_numbers)
    if new_total > old_total:
        return 1
    if new_total < old_total:
        return -1
    return 0


def _benefit_context(value: str) -> str:
    normalized = value.lower().replace("-", "_").replace(" ", "_")
    if normalized in {"employee_cost", "employee_costs", "cost", "costs"}:
        return "employee_cost"
    if normalized in {
        "employer_funding",
        "employer_fundings",
        "funding",
        "fundings",
    }:
        return "employer_funding"
    return normalized


def _numbers(value: str | None) -> list[float]:
    if value is None:
        return []
    currency = [
        float(item.replace("$", "").replace(",", "").strip())
        for item in _CURRENCY_PATTERN.findall(value)
    ]
    if currency:
        return currency
    return [float(item) for item in _PERCENT_PATTERN.findall(value)]


def _broad_population(value: str) -> bool:
    lowered = value.lower()
    return any(term in lowered for term in ("family", "all employees", "full-time", "full time"))
