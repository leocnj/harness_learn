from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation

from benefits_compare.align import align_inventories
from benefits_compare.contracts import (
    AlignmentStatus,
    AssessedFinding,
    AssessmentBatch,
    BenefitFact,
    CandidateFinding,
    ChangeType,
    CoverageLedger,
    DocumentInventory,
    EvidenceRef,
    EvidenceStatus,
    Materiality,
    SectionAlignment,
    VerificationIssue,
    VerificationResult,
)
from benefits_compare.diff import detect_changes

_SPACE_PATTERN = re.compile(r"\s+")
_FOOTNOTE_PATTERN = re.compile(r"\s*(?:\[\d+\]|\(\d+\)|\b\d+[).])\s*")
_DATE_PATTERN = re.compile(r"\b(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4})\b")
_NUMERIC_TOKEN_PATTERN = re.compile(
    r"(?P<currency>\$\s*\d+(?:,\d{3})*(?:\.\d+)?|\d+(?:,\d{3})*(?:\.\d+)?\s*(?:usd|dollars?))"
    r"|(?P<percent>\d+(?:,\d{3})*(?:\.\d+)?\s*(?:%|percent))"
    r"|(?P<number>(?<![A-Za-z])\d+(?:,\d{3})*(?:\.\d+)?)",
    re.IGNORECASE,
)
_SALARY_BAND_PATTERN = re.compile(
    r"\bsalary\b(?:\s+(?:band|range))?\s*(?P<operator><=|>=|<|>)\s*\$?\s*"
    r"(?P<amount>\d+(?:,\d{3})*(?:\.\d+)?)(?P<suffix>k|m)?\b",
    re.IGNORECASE,
)
_NEGATED_PATTERN = re.compile(r"\b(?:not|no|never|without)\b", re.IGNORECASE)
_ADJACENT_UNIT_STOPWORDS = {
    "a",
    "an",
    "and",
    "at",
    "before",
    "by",
    "for",
    "from",
    "in",
    "is",
    "no",
    "not",
    "of",
    "on",
    "or",
    "the",
    "to",
    "until",
    "without",
}
_UNIT_ALIASES = {
    "count": "counts",
    "counts": "counts",
    "day": "days",
    "days": "days",
    "hour": "hours",
    "hours": "hours",
    "month": "months",
    "months": "months",
    "quarter": "quarters",
    "quarters": "quarters",
    "visit": "visits",
    "visits": "visits",
    "week": "weeks",
    "weeks": "weeks",
    "year": "years",
    "years": "years",
}
_PLAN_PATTERN = re.compile(
    r"\b(?:ppo|hdhp|hsa|hra|fsa)(?:\s+\d+(?:,\d{3})*(?:\.\d+)?)?\b"
    r"|\b(?:plan|tier|level)\s*[:=]?\s*[a-z][a-z0-9-]*(?:\s+\d+(?:,\d{3})*(?:\.\d+)?)?\b",
    re.IGNORECASE,
)
_NETWORK_PATTERN = re.compile(r"\b(?:out[- ]of[- ]network|in[- ]network)\b", re.IGNORECASE)
_POPULATION_PATTERN = re.compile(
    r"\b(?:employees?\s+only|team\s+members?\s+only|spouses?\s+only|"
    r"employees?|team\s+members?|spouses?|family|dependents?|full[- ]time|part[- ]time)\b",
    re.IGNORECASE,
)
_DEDUCTIBLE_PATTERN = re.compile(r"\b(?:before|after)\s+deductible\b", re.IGNORECASE)
_TIER_PATTERN = re.compile(r"\b(?:tier|level)\s+\d+\b", re.IGNORECASE)
_DIMENSION_PATTERNS = (
    ("plan", _PLAN_PATTERN),
    ("network", _NETWORK_PATTERN),
    ("population", _POPULATION_PATTERN),
    ("deductible", _DEDUCTIBLE_PATTERN),
    ("tier", _TIER_PATTERN),
)
_HARD_MATERIALITIES = {Materiality.HIGH, Materiality.CRITICAL}
_CHANGE_WITH_OLD_SUPPORT = {
    ChangeType.NUMERIC_CHANGED,
    ChangeType.TEXT_CHANGED,
    ChangeType.QUALIFIER_CHANGED,
    ChangeType.ENTITY_CHANGED,
    ChangeType.REMOVED,
}
_CHANGE_WITH_NEW_SUPPORT = {
    ChangeType.NUMERIC_CHANGED,
    ChangeType.TEXT_CHANGED,
    ChangeType.QUALIFIER_CHANGED,
    ChangeType.ENTITY_CHANGED,
    ChangeType.ADDED,
}


def verify_findings(
    old: DocumentInventory,
    new: DocumentInventory,
    batch: AssessmentBatch,
) -> VerificationResult:
    """Verify assessed findings and account for comparison coverage."""

    old_evidence = {item.evidence_id: item for item in old.evidence}
    new_evidence = {item.evidence_id: item for item in new.evidence}
    old_facts = _facts_by_evidence(old.facts)
    new_facts = _facts_by_evidence(new.facts)
    alignments = align_inventories(old, new)
    deterministic_candidates = tuple(detect_changes(old, new, alignments))
    findings = tuple(sorted(batch.findings, key=lambda item: item.finding_id))
    candidate_bindings, ambiguous_candidate_findings = _candidate_bindings(
        findings,
        deterministic_candidates,
    )

    issues: list[VerificationIssue] = _coverage_issues(
        old,
        new,
        batch,
        alignments,
        findings,
        deterministic_candidates,
    )
    accepted: list[AssessedFinding] = []
    for finding in findings:
        finding_issues = _verify_finding(
            finding,
            old_evidence,
            new_evidence,
            old_facts,
            new_facts,
            deterministic_candidates,
        )
        issues.extend(finding_issues)
        if not finding_issues:
            accepted.append(finding)

    issues.extend(
        _candidate_coverage_issues(
            deterministic_candidates,
            candidate_bindings,
            ambiguous_candidate_findings,
        )
    )
    coverage = _coverage_ledger(
        old,
        new,
        batch,
        deterministic_candidates,
        findings,
        alignments,
        candidate_bindings,
    )
    hard_failure = any(issue.severity in _HARD_MATERIALITIES for issue in issues)
    complete = (
        not hard_failure
        and batch.complete
        and not coverage.failed_packet_ids
        and not coverage.skipped_packet_ids
    )
    return VerificationResult(
        findings=tuple(accepted),
        issues=tuple(issues),
        coverage=coverage,
        complete=complete,
    )


def _verify_finding(
    finding: AssessedFinding,
    old_evidence: dict[str, EvidenceRef],
    new_evidence: dict[str, EvidenceRef],
    old_facts: dict[str, tuple[BenefitFact, ...]],
    new_facts: dict[str, tuple[BenefitFact, ...]],
    deterministic_candidates: tuple[CandidateFinding, ...],
) -> list[VerificationIssue]:
    issues: list[VerificationIssue] = []
    if finding.evidence_status is EvidenceStatus.MISSING:
        issues.append(_issue("missing_evidence", finding, "finding evidence is marked missing"))
    elif finding.evidence_status is EvidenceStatus.CONFLICTING:
        issues.append(
            _issue("conflicting_evidence", finding, "finding evidence is marked conflicting")
        )
    elif finding.evidence_status is EvidenceStatus.PARTIAL:
        issues.append(_issue("partial_evidence", finding, "finding evidence is marked partial"))

    if finding.change_type in _CHANGE_WITH_OLD_SUPPORT:
        issues.extend(
            _verify_side_support(
                finding,
                side="old",
                value=finding.old_value,
                evidence_ids=finding.old_evidence_ids,
                evidence=old_evidence,
                facts=old_facts,
            )
        )
    if finding.change_type in _CHANGE_WITH_NEW_SUPPORT:
        issues.extend(
            _verify_side_support(
                finding,
                side="new",
                value=finding.new_value,
                evidence_ids=finding.new_evidence_ids,
                evidence=new_evidence,
                facts=new_facts,
            )
        )

    if finding.change_type in {ChangeType.ADDED, ChangeType.REMOVED} and not any(
        _matches_absence_candidate(finding, candidate) for candidate in deterministic_candidates
    ):
        issues.append(
            _issue(
                "missing_absence_search",
                finding,
                "added or removed finding lacks a document-wide absence-search record",
            )
        )
    return _unique_issues(issues)


def _verify_side_support(
    finding: AssessedFinding,
    *,
    side: str,
    value: str | None,
    evidence_ids: tuple[str, ...],
    evidence: dict[str, EvidenceRef],
    facts: dict[str, tuple[BenefitFact, ...]],
) -> list[VerificationIssue]:
    if value is None:
        return [
            _issue(
                f"missing_{side}_value",
                finding,
                f"{side} value is required for {finding.change_type.value} verification",
            )
        ]
    if not evidence_ids:
        return [
            _issue(
                f"missing_{side}_evidence",
                finding,
                f"{side} evidence is required to support {value!r}",
            )
        ]

    unresolved = tuple(evidence_id for evidence_id in evidence_ids if evidence_id not in evidence)
    if unresolved:
        return [
            _issue(
                "unresolved_evidence_id",
                finding,
                f"{side} evidence IDs do not resolve: {', '.join(unresolved)}",
            )
        ]

    evidence_items = tuple(evidence[evidence_id] for evidence_id in evidence_ids)
    linked_facts = tuple(
        fact for evidence_id in evidence_ids for fact in facts.get(evidence_id, ())
    )
    cited_table_evidence_ids = {
        item.evidence_id for item in evidence_items if item.table_context is not None
    }
    linked_table_evidence_ids = {
        fact_evidence_id
        for fact in linked_facts
        for fact_evidence_id in fact.evidence_ids
        if fact_evidence_id in evidence and evidence[fact_evidence_id].table_context is not None
    }
    if linked_table_evidence_ids and not cited_table_evidence_ids.intersection(
        linked_table_evidence_ids
    ):
        return [
            _issue(
                f"unsupported_{side}_value",
                finding,
                f"{side} evidence cites a shared footnote without the row or cell evidence supporting {value!r}",
            )
        ]
    table_bound_facts = tuple(
        fact
        for fact in linked_facts
        if cited_table_evidence_ids.intersection(
            {
                fact_evidence_id
                for fact_evidence_id in fact.evidence_ids
                if fact_evidence_id in evidence
                and evidence[fact_evidence_id].table_context is not None
            }
        )
    )
    support_facts = table_bound_facts if linked_table_evidence_ids else linked_facts
    if not _value_supported(value, evidence_items, support_facts):
        return [
            _issue(
                f"unsupported_{side}_value",
                finding,
                f"{side} evidence does not support {value!r}",
            )
        ]

    table_issue = _table_context_issue(finding, evidence_items, linked_facts)
    return [table_issue] if table_issue is not None else []


def _value_supported(
    value: str,
    evidence: Iterable[EvidenceRef],
    facts: Iterable[BenefitFact],
) -> bool:
    support_candidates: list[tuple[str, str]] = [(item.excerpt, item.excerpt) for item in evidence]
    for fact in facts:
        fact_context = " ".join((fact.context, *fact.qualifiers))
        support_candidates.extend(
            (candidate, fact_context)
            for candidate in (fact.raw_value, fact.normalized_value)
            if candidate is not None
        )
        support_candidates.extend((qualifier, qualifier) for qualifier in fact.qualifiers)

    expected_numbers = _numeric_signature(value)
    if expected_numbers is not None:
        expected_qualifiers = _dimension_values(value)
        return any(
            expected_numbers == _numeric_signature(candidate)
            and _qualifiers_compatible(
                expected_qualifiers,
                _dimension_values(f"{candidate} {candidate_context}"),
            )
            for candidate, candidate_context in support_candidates
        )

    candidates = [candidate for candidate, _ in support_candidates]
    expected = _normalized_text(value)
    if any(expected == _normalized_text(candidate) for candidate in candidates):
        return True
    return any(_contains_normalized(candidate, expected) for candidate in candidates)


def _table_context_issue(
    finding: AssessedFinding,
    evidence: Iterable[EvidenceRef],
    facts: Iterable[BenefitFact],
) -> VerificationIssue | None:
    table_items = tuple(item for item in evidence if item.table_context is not None)
    if not table_items:
        return None

    fact_context = " ".join(fact.context for fact in facts)
    for item in table_items:
        context = item.table_context
        assert context is not None
        labels = (*context.row_labels, *context.column_labels)
        if not labels or any(not label.strip() for label in labels):
            return _issue(
                "incomplete_table_context",
                finding,
                f"table evidence {item.evidence_id} lacks row and column labels",
            )
        label_context = _normalized_text(" ".join(labels))
        claim_dimensions = _dimension_values(finding.affected_population)
        label_dimensions = _dimension_values(label_context)
        fact_dimensions = _dimension_values(fact_context)
        for dimension, expected_values in claim_dimensions.items():
            label_values = label_dimensions.get(dimension, set())
            fact_values = fact_dimensions.get(dimension, set())
            if label_values and expected_values.issubset(label_values):
                continue
            if (
                dimension == "plan"
                and expected_values.issubset(fact_values)
                and _generic_plan_label_matches(label_values, expected_values)
            ):
                continue
            if not label_values and expected_values.issubset(fact_values):
                continue
            return _issue(
                "incomplete_table_context",
                finding,
                f"table evidence {item.evidence_id} does not match {dimension} context",
            )
    return None


def _generic_plan_label_matches(
    label_values: set[str],
    expected_values: set[str],
) -> bool:
    if not label_values:
        return False
    return all(
        any(expected == label or expected.startswith(f"{label}-") for label in label_values)
        for expected in expected_values
    )


def _coverage_ledger(
    old: DocumentInventory,
    new: DocumentInventory,
    batch: AssessmentBatch,
    deterministic_candidates: tuple[CandidateFinding, ...],
    findings: tuple[AssessedFinding, ...],
    alignments: Iterable[SectionAlignment],
    candidate_bindings: dict[str, str],
) -> CoverageLedger:
    alignment_values = tuple(alignments)
    aligned_section_ids = sorted(
        section_id
        for alignment in alignment_values
        if alignment.status in {AlignmentStatus.MATCHED, AlignmentStatus.AMBIGUOUS}
        for section_id in (alignment.old_section_id, alignment.new_section_id)
        if section_id is not None
    )
    candidate_ids = sorted(candidate.finding_id for candidate in deterministic_candidates)
    assessed_candidate_ids = sorted(set(candidate_bindings.values()))
    packet_ids = tuple(sorted(packet.packet_id for packet in batch.packets))
    failed_packet_ids = tuple(
        sorted(packet.packet_id for packet in batch.packets if not packet.complete)
    )
    skipped_packet_ids = tuple(sorted(packet.packet_id for packet in batch.skipped_packets))
    source_pages = tuple(
        sorted({page.pdf_page for inventory in (old, new) for page in inventory.document.pages})
    )
    processed_pages = tuple(
        sorted(
            {
                page.pdf_page
                for inventory in (old, new)
                for page in inventory.document.pages
                if page.extraction_status.value != "image_only"
            }
        )
    )
    return CoverageLedger(
        source_pages=source_pages,
        processed_pages=processed_pages,
        section_ids=tuple(
            sorted(
                {section.section_id for inventory in (old, new) for section in inventory.sections}
            )
        ),
        aligned_section_ids=tuple(aligned_section_ids),
        candidate_ids=tuple(candidate_ids),
        assessed_candidate_ids=tuple(assessed_candidate_ids),
        packet_ids=packet_ids,
        failed_packet_ids=failed_packet_ids,
        skipped_packet_ids=skipped_packet_ids,
    )


def _candidate_coverage_issues(
    deterministic_candidates: tuple[CandidateFinding, ...],
    candidate_bindings: dict[str, str],
    ambiguous_candidate_findings: tuple[str, ...],
) -> list[VerificationIssue]:
    missing_ids = tuple(
        candidate.finding_id
        for candidate in deterministic_candidates
        if candidate.finding_id not in candidate_bindings.values()
    )
    issues: list[VerificationIssue] = []
    if missing_ids:
        issues.append(
            VerificationIssue(
                code="missing_candidate_coverage",
                finding_id=None,
                severity=Materiality.CRITICAL,
                message=f"deterministic candidates lack assessment coverage: {', '.join(missing_ids)}",
            )
        )
    for finding_id in ambiguous_candidate_findings:
        issues.append(
            VerificationIssue(
                code="ambiguous_candidate_coverage",
                finding_id=finding_id,
                severity=Materiality.CRITICAL,
                message="assessment finding binds to zero or multiple deterministic candidates",
            )
        )
    return issues


def _coverage_issues(
    old: DocumentInventory,
    new: DocumentInventory,
    batch: AssessmentBatch,
    alignments: Iterable[SectionAlignment],
    findings: tuple[AssessedFinding, ...],
    deterministic_candidates: tuple[CandidateFinding, ...],
) -> list[VerificationIssue]:
    alignment_values = tuple(alignments)
    issues: list[VerificationIssue] = []
    for inventory in (old, new):
        document_warning_requires_coverage = _warning_requires_coverage(inventory.document.warnings)
        if (
            not inventory.document.complete
            or inventory.warnings
            or document_warning_requires_coverage
        ):
            issues.append(
                VerificationIssue(
                    code="incomplete_inventory",
                    finding_id=None,
                    severity=Materiality.CRITICAL,
                    message=f"{inventory.document.source_filename} inventory is incomplete or carries warnings",
                )
            )
        elif inventory.document.warnings:
            issues.append(
                VerificationIssue(
                    code="document_warning",
                    finding_id=None,
                    severity=Materiality.LOW,
                    message=(
                        f"{inventory.document.source_filename} document warning: "
                        f"{', '.join(inventory.document.warnings)}"
                    ),
                )
            )
        if (
            not inventory.document.source_path
            or not inventory.document.source_filename
            or not inventory.document.pages
            or not inventory.sections
            or not inventory.evidence
        ):
            issues.append(
                VerificationIssue(
                    code="missing_inventory_coverage",
                    finding_id=None,
                    severity=Materiality.CRITICAL,
                    message=f"{inventory.document.source_filename} inventory lacks source, page, section, or evidence coverage",
                )
            )
        for page in inventory.document.pages:
            page_status = page.extraction_status.value
            if page_status == "image_only":
                issues.append(
                    VerificationIssue(
                        code="image_only_page",
                        finding_id=None,
                        severity=Materiality.CRITICAL,
                        message=(
                            f"{inventory.document.source_filename} page {page.pdf_page} is image-only"
                            + (f": {', '.join(page.warnings)}" if page.warnings else "")
                        ),
                    )
                )
            elif page_status == "empty":
                issues.append(
                    VerificationIssue(
                        code="empty_page",
                        finding_id=None,
                        severity=Materiality.CRITICAL,
                        message=(
                            f"{inventory.document.source_filename} page {page.pdf_page} is empty"
                            + (f": {', '.join(page.warnings)}" if page.warnings else "")
                        ),
                    )
                )
            elif page_status == "partial":
                issues.append(
                    VerificationIssue(
                        code="partial_page",
                        finding_id=None,
                        severity=Materiality.CRITICAL,
                        message=(
                            f"{inventory.document.source_filename} page {page.pdf_page} is partially extracted"
                            + (f": {', '.join(page.warnings)}" if page.warnings else "")
                        ),
                    )
                )
            elif page.warnings:
                required = _warning_requires_coverage(page.warnings)
                issues.append(
                    VerificationIssue(
                        code="page_extraction_warning" if required else "page_warning",
                        finding_id=None,
                        severity=Materiality.CRITICAL if required else Materiality.LOW,
                        message=(
                            f"{inventory.document.source_filename} page {page.pdf_page} extraction warning: "
                            f"{', '.join(page.warnings)}"
                        ),
                    )
                )

    for packet in batch.packets:
        packet_finding_ids = tuple(finding.finding_id for finding in packet.findings)
        for warning in packet.warnings:
            finding_context = (
                f"; findings: {', '.join(packet_finding_ids)}" if packet_finding_ids else ""
            )
            issues.append(
                VerificationIssue(
                    code="packet_warning",
                    finding_id=packet_finding_ids[0] if len(packet_finding_ids) == 1 else None,
                    severity=Materiality.LOW,
                    message=(
                        f"assessment packet {packet.packet_id} warning{finding_context}: {warning}"
                    ),
                )
            )
        if not packet.complete:
            issues.append(
                VerificationIssue(
                    code="failed_packet",
                    finding_id=None,
                    severity=Materiality.CRITICAL,
                    message=f"assessment packet {packet.packet_id} is incomplete",
                )
            )
    for packet in batch.skipped_packets:
        issues.append(
            VerificationIssue(
                code="skipped_packet",
                finding_id=None,
                severity=Materiality.CRITICAL,
                message=(
                    f"assessment packet {packet.packet_id} was skipped: {packet.reason} "
                    f"({packet.serialized_chars} > {packet.max_serialized_chars} characters)"
                ),
            )
        )
    if not batch.complete and not any(not packet.complete for packet in batch.packets):
        issues.append(
            VerificationIssue(
                code="assessment_incomplete",
                finding_id=None,
                severity=Materiality.CRITICAL,
                message="assessment batch is incomplete",
            )
        )

    has_benefit_content = any(
        _alignment_has_benefit(old, new, alignment) for alignment in alignment_values
    )
    if (not batch.packets and has_benefit_content) or (
        batch.packets and not batch.findings and deterministic_candidates
    ):
        issues.append(
            VerificationIssue(
                code="missing_assessment_coverage",
                finding_id=None,
                severity=Materiality.CRITICAL,
                message="assessment coverage is missing for benefit content or deterministic candidates",
            )
        )

    for alignment in alignment_values:
        if alignment.status is AlignmentStatus.AMBIGUOUS and _alignment_has_benefit(
            old, new, alignment
        ):
            issues.append(
                VerificationIssue(
                    code="unresolved_alignment",
                    finding_id=None,
                    severity=Materiality.CRITICAL,
                    message=f"benefit-bearing alignment {alignment.alignment_id} is ambiguous",
                )
            )
        if alignment.status in {
            AlignmentStatus.OLD_ONLY,
            AlignmentStatus.NEW_ONLY,
        } and _alignment_has_benefit(old, new, alignment):
            expected_change = (
                ChangeType.REMOVED
                if alignment.status is AlignmentStatus.OLD_ONLY
                else ChangeType.ADDED
            )
            relevant = any(
                finding.change_type is expected_change
                and _matches_absence_candidate(finding, candidate)
                and _candidate_touches_alignment(candidate, alignment, old, new)
                for finding in findings
                for candidate in deterministic_candidates
            )
            if not relevant:
                issues.append(
                    VerificationIssue(
                        code="unresolved_alignment",
                        finding_id=None,
                        severity=Materiality.CRITICAL,
                        message=f"benefit-bearing alignment {alignment.alignment_id} has no verified disposition",
                    )
                )
    return issues


def _alignment_has_benefit(
    old: DocumentInventory,
    new: DocumentInventory,
    alignment: SectionAlignment,
) -> bool:
    for inventory, section_id in (
        (old, alignment.old_section_id),
        (new, alignment.new_section_id),
    ):
        if section_id is None:
            continue
        section = next((item for item in inventory.sections if item.section_id == section_id), None)
        if section is not None and (section.fact_ids or section.evidence_ids):
            return True
        if any(fact.section_id == section_id for fact in inventory.facts):
            return True
    return False


def _warning_requires_coverage(warnings: tuple[str, ...]) -> bool:
    warning_text = " ".join(warnings).lower()
    return any(
        marker in warning_text
        for marker in (
            "empty page",
            "empty extraction",
            "unreadable",
            "image-only",
            "image only",
            "extraction failed",
            "extraction error",
            "missing extraction",
            "partial extraction",
            "no text",
            "no extractable",
            "not extractable",
        )
    )


def _alignment_evidence_ids(
    old: DocumentInventory,
    new: DocumentInventory,
    alignment: SectionAlignment,
) -> set[str]:
    result: set[str] = set()
    for inventory, section_id in (
        (old, alignment.old_section_id),
        (new, alignment.new_section_id),
    ):
        if section_id is None:
            continue
        section = next((item for item in inventory.sections if item.section_id == section_id), None)
        if section is not None:
            result.update(section.evidence_ids)
        result.update(
            evidence_id
            for fact in inventory.facts
            if fact.section_id == section_id
            for evidence_id in fact.evidence_ids
        )
    return result


def _candidate_touches_alignment(
    finding: CandidateFinding,
    alignment: SectionAlignment,
    old: DocumentInventory,
    new: DocumentInventory,
) -> bool:
    return bool(
        set(finding.old_evidence_ids + finding.new_evidence_ids).intersection(
            _alignment_evidence_ids(old, new, alignment)
        )
    )


def _matches_absence_candidate(
    finding: AssessedFinding,
    candidate: CandidateFinding,
) -> bool:
    return (
        "absence-search" in candidate.detector_sources
        and finding.benefit_category == candidate.benefit_category
        and finding.change_type is candidate.change_type
        and _population_compatible(finding.affected_population, candidate.affected_population)
        and _claim_values_equal(finding.old_value, candidate.old_value)
        and _claim_values_equal(finding.new_value, candidate.new_value)
        and tuple(sorted(finding.old_evidence_ids)) == tuple(sorted(candidate.old_evidence_ids))
        and tuple(sorted(finding.new_evidence_ids)) == tuple(sorted(candidate.new_evidence_ids))
    )


def _candidate_bindings(
    findings: tuple[AssessedFinding, ...],
    candidates: tuple[CandidateFinding, ...],
) -> tuple[dict[str, str], tuple[str, ...]]:
    bindings: dict[str, str] = {}
    used_candidate_ids: set[str] = set()
    ambiguous_findings: list[str] = []
    for finding in findings:
        matches = tuple(
            candidate
            for candidate in candidates
            if _candidate_assessment_matches(finding, candidate)
        )
        if len(matches) != 1 or matches[0].finding_id in used_candidate_ids:
            if matches:
                ambiguous_findings.append(finding.finding_id)
            continue
        candidate_id = matches[0].finding_id
        bindings[finding.finding_id] = candidate_id
        used_candidate_ids.add(candidate_id)
    return bindings, tuple(ambiguous_findings)


def _candidate_assessment_matches(
    finding: AssessedFinding,
    candidate: CandidateFinding,
) -> bool:
    if candidate.change_type in {ChangeType.ADDED, ChangeType.REMOVED}:
        return _matches_absence_candidate(finding, candidate)
    return (
        finding.benefit_category == candidate.benefit_category
        and finding.change_type is candidate.change_type
        and _population_compatible(finding.affected_population, candidate.affected_population)
        and _claim_values_equal(finding.old_value, candidate.old_value)
        and _claim_values_equal(finding.new_value, candidate.new_value)
        and _evidence_side_overlaps(finding.old_evidence_ids, candidate.old_evidence_ids)
        and _evidence_side_overlaps(finding.new_evidence_ids, candidate.new_evidence_ids)
    )


def _evidence_side_overlaps(
    finding_evidence_ids: tuple[str, ...],
    candidate_evidence_ids: tuple[str, ...],
) -> bool:
    finding_ids = set(finding_evidence_ids)
    candidate_ids = set(candidate_evidence_ids)
    if not finding_ids or not candidate_ids:
        return not finding_ids and not candidate_ids
    return bool(finding_ids.intersection(candidate_ids))


def _claim_values_equal(left: str | None, right: str | None) -> bool:
    if left is None or right is None:
        return left is right
    if _normalized_text(left) == _normalized_text(right):
        return True
    left_numeric = _numeric_signature(left)
    right_numeric = _numeric_signature(right)
    return (
        left_numeric is not None
        and left_numeric == right_numeric
        and _dimension_values(left) == _dimension_values(right)
    )


def _population_compatible(claim: str, candidate: str) -> bool:
    claim_dimensions = _dimension_values(claim)
    candidate_dimensions = _dimension_values(candidate)
    if claim_dimensions:
        return all(
            values.issubset(candidate_dimensions.get(dimension, set()))
            for dimension, values in claim_dimensions.items()
        )
    return _normalized_text(claim) == _normalized_text(candidate)


def _facts_by_evidence(facts: Iterable[BenefitFact]) -> dict[str, tuple[BenefitFact, ...]]:
    grouped: defaultdict[str, list[BenefitFact]] = defaultdict(list)
    for fact in facts:
        for evidence_id in fact.evidence_ids:
            grouped[evidence_id].append(fact)
    return {evidence_id: tuple(values) for evidence_id, values in grouped.items()}


def _normalized_text(value: str) -> str:
    return _SPACE_PATTERN.sub(" ", _FOOTNOTE_PATTERN.sub(" ", value.lower())).strip()


def _contains_normalized(candidate: str, expected: str) -> bool:
    candidate_text = _normalized_text(candidate)
    if not expected or candidate_text == expected:
        return candidate_text == expected
    match = re.search(rf"(?<!\w){re.escape(expected)}(?!\w)", candidate_text)
    if match is None:
        return False
    prefix = candidate_text[: match.start()]
    return re.search(r"\b(?:not|no|never|without)\b[\W_]*$", prefix) is None


def _dimension_values(value: str) -> dict[str, set[str]]:
    normalized = _normalized_text(value)
    dimensions: dict[str, set[str]] = {}
    for dimension, pattern in _DIMENSION_PATTERNS:
        matches = {
            _normalize_dimension_value(dimension, match.group(0))
            for match in pattern.finditer(normalized)
        }
        if matches:
            dimensions[dimension] = matches
    salary = _salary_signature(normalized)
    if salary is not None:
        dimensions["salary"] = {f"{salary[0]} {salary[1]}"}
    return dimensions


def _normalize_dimension_value(dimension: str, value: str) -> str:
    normalized = _normalized_text(value).replace("-", " ")
    if dimension == "plan":
        normalized = re.sub(r"^(?:plan|tier|level)\s*[:=]?\s*", "", normalized)
    if dimension == "population":
        if normalized in {
            "employee",
            "employees",
            "employee only",
            "employees only",
            "team member",
            "team members",
            "team member only",
            "team members only",
        }:
            return "employee-only"
        if normalized in {"spouse", "spouses", "spouse only", "spouses only"}:
            return "spouse-only"
        if normalized in {"dependent", "dependents"}:
            return "dependents"
    return normalized.replace(" ", "-")


def _qualifiers_compatible(
    expected: dict[str, set[str]],
    candidate: dict[str, set[str]],
) -> bool:
    return all(
        values.issubset(candidate.get(dimension, set())) for dimension, values in expected.items()
    )


def _numeric_signature(value: str) -> tuple[bool, tuple[tuple[str, str], ...]] | None:
    values: list[tuple[int, tuple[str, str]]] = []
    date_spans: list[tuple[int, int]] = []
    for match in _DATE_PATTERN.finditer(value):
        date_spans.append((match.start(), match.end()))
        date_unit = _date_context_unit(value, match)
        values.append((match.start(), (f"date:{date_unit}", _normalized_date(match.group(0)))))

    for match in _NUMERIC_TOKEN_PATTERN.finditer(value):
        if any(start <= match.start() < end for start, end in date_spans):
            continue
        if match.group("currency") is not None:
            unit = "currency"
        elif match.group("percent") is not None:
            unit = "percent"
        else:
            unit = _adjacent_unit(value, match)
        raw = match.group(0)
        raw = re.sub(r"[^0-9.,]", "", raw)
        try:
            number = Decimal(raw.replace(",", "")).normalize()
        except InvalidOperation:
            continue
        text = format(number, "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        values.append((match.start(), (unit, text or "0")))
    if not values:
        return None
    values.sort(key=lambda item: item[0])
    return _NEGATED_PATTERN.search(value) is not None, tuple(signature for _, signature in values)


def _adjacent_unit(value: str, match: re.Match[str]) -> str:
    after = value[match.end() :]
    next_word = re.match(r"\s*([A-Za-z]+(?:[-/][A-Za-z]+)?)", after)
    if next_word is not None:
        first = next_word.group(1).lower()
        if first not in _ADJACENT_UNIT_STOPWORDS:
            if first in {"each", "every", "per"}:
                second_word = re.match(
                    r"\s*[A-Za-z]+(?:[-/][A-Za-z]+)?\s+([A-Za-z]+(?:[-/][A-Za-z]+)?)",
                    after,
                )
                if second_word is not None:
                    return _normalize_unit(f"{first} {second_word.group(1)}")
            return _normalize_unit(first)

    before = value[: match.start()]
    previous_word = re.search(r"([A-Za-z]+(?:[-/][A-Za-z]+)?)\s*$", before)
    if previous_word is not None:
        previous = previous_word.group(1).lower()
        if previous not in _ADJACENT_UNIT_STOPWORDS:
            return _normalize_unit(previous)
    return "number"


def _date_context_unit(value: str, match: re.Match[str]) -> str:
    after = value[match.end() :]
    next_word = re.match(r"\s*([A-Za-z]+(?:[-/][A-Za-z]+)?)", after)
    if next_word is None:
        return "date"
    unit = next_word.group(1).lower()
    if unit in _ADJACENT_UNIT_STOPWORDS:
        return "date"
    return _normalize_unit(unit)


def _normalize_unit(value: str) -> str:
    normalized = _SPACE_PATTERN.sub(" ", value.lower().replace("-", " ")).strip()
    return _UNIT_ALIASES.get(normalized, normalized.replace(" ", "-"))


def _normalized_date(value: str) -> str:
    parts = [int(part) for part in re.split(r"[-/]", value)]
    if len(str(parts[0])) == 4:
        year, month, day = parts
    else:
        month, day, year = parts
        if year < 100:
            year += 2000
    return f"{year:04d}-{month:02d}-{day:02d}"


def _salary_signature(value: str) -> tuple[str, str] | None:
    match = _SALARY_BAND_PATTERN.search(value)
    if match is None:
        return None
    amount = Decimal(match.group("amount").replace(",", ""))
    suffix = (match.group("suffix") or "").lower()
    if suffix == "k":
        amount *= 1_000
    elif suffix == "m":
        amount *= 1_000_000
    text = format(amount.normalize(), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return match.group("operator"), text


def _issue(code: str, finding: AssessedFinding, message: str) -> VerificationIssue:
    return VerificationIssue(
        code=code,
        finding_id=finding.finding_id,
        severity=finding.materiality,
        message=message,
    )


def _unique_issues(issues: Iterable[VerificationIssue]) -> list[VerificationIssue]:
    seen: set[tuple[str, str | None]] = set()
    result: list[VerificationIssue] = []
    for issue in issues:
        key = (issue.code, issue.finding_id)
        if key in seen:
            continue
        seen.add(key)
        result.append(issue)
    return result
