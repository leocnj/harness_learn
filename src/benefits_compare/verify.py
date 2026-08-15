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

_SPACE_PATTERN = re.compile(r"\s+")
_FOOTNOTE_PATTERN = re.compile(r"\s*(?:\[\d+\]|\(\d+\)|\b\d+[).])\s*")
_NUMBER_PATTERN = re.compile(r"(?<![A-Za-z])\d+(?:,\d{3})*(?:\.\d+)?")
_SALARY_PATTERN = re.compile(r"\bsalary\b|\$\s*\d|\b\d+\s*k\b|[<>]=?\s*\$", re.IGNORECASE)
_CONTEXT_MARKERS = (
    "salary",
    "full-time",
    "full time",
    "part-time",
    "part time",
    "employee",
    "spouse",
    "family",
    "ppo",
    "hdhp",
    "hsa",
    "hra",
    "fsa",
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
    findings = tuple(sorted(batch.findings, key=lambda item: item.finding_id))
    coverage = _coverage_ledger(old, new, batch, findings, alignments)

    issues: list[VerificationIssue] = _coverage_issues(
        old,
        new,
        batch,
        alignments,
        findings,
    )
    accepted: list[AssessedFinding] = []
    for finding in findings:
        finding_issues = _verify_finding(
            finding,
            old_evidence,
            new_evidence,
            old_facts,
            new_facts,
        )
        issues.extend(finding_issues)
        if not finding_issues:
            accepted.append(finding)

    hard_failure = any(issue.severity in _HARD_MATERIALITIES for issue in issues)
    complete = not hard_failure and batch.complete and not coverage.failed_packet_ids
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
) -> list[VerificationIssue]:
    issues: list[VerificationIssue] = []
    if finding.evidence_status is EvidenceStatus.MISSING:
        issues.append(_issue("missing_evidence", finding, "finding evidence is marked missing"))
    elif finding.evidence_status is EvidenceStatus.CONFLICTING:
        issues.append(
            _issue("conflicting_evidence", finding, "finding evidence is marked conflicting")
        )
    elif finding.evidence_status is EvidenceStatus.PARTIAL:
        issues.append(
            _issue("partial_evidence", finding, "finding evidence is marked partial")
        )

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

    if finding.change_type in {ChangeType.ADDED, ChangeType.REMOVED} and (
        "absence-search" not in finding.detector_sources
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
        fact
        for evidence_id in evidence_ids
        for fact in facts.get(evidence_id, ())
    )
    if not _value_supported(value, evidence_items, linked_facts):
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
    candidates = [item.excerpt for item in evidence]
    for fact in facts:
        candidates.extend(
            candidate
            for candidate in (fact.raw_value, fact.normalized_value, *fact.qualifiers)
            if candidate is not None
        )
    expected = _normalized_text(value)
    if any(expected == _normalized_text(candidate) for candidate in candidates):
        return True
    if any(_contains_normalized(candidate, expected) for candidate in candidates):
        return True

    expected_numbers = _number_signature(value)
    if not expected_numbers:
        return False
    return any(expected_numbers == _number_signature(candidate) for candidate in candidates)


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
        searchable_context = _normalized_text(" ".join((*labels, fact_context)))
        affected = _normalized_text(finding.affected_population)
        if _SALARY_PATTERN.search(finding.affected_population) and not _SALARY_PATTERN.search(
            searchable_context
        ):
            return _issue(
                "incomplete_table_context",
                finding,
                f"table evidence {item.evidence_id} omits the salary-band dimension",
            )
        for marker in _CONTEXT_MARKERS:
            if marker in affected and marker not in searchable_context:
                return _issue(
                    "incomplete_table_context",
                    finding,
                    f"table evidence {item.evidence_id} omits context dimension {marker!r}",
                )
    return None


def _coverage_ledger(
    old: DocumentInventory,
    new: DocumentInventory,
    batch: AssessmentBatch,
    findings: tuple[AssessedFinding, ...],
    alignments: Iterable[SectionAlignment],
) -> CoverageLedger:
    alignment_values = tuple(alignments)
    aligned_section_ids = sorted(
        section_id
        for alignment in alignment_values
        if alignment.status in {AlignmentStatus.MATCHED, AlignmentStatus.AMBIGUOUS}
        for section_id in (alignment.old_section_id, alignment.new_section_id)
        if section_id is not None
    )
    candidate_ids = sorted({finding.finding_id for finding in findings})
    assessed_candidate_ids = sorted(
        {
            finding.finding_id
            for finding in findings
            if finding.model_packet_ids
        }
    )
    packet_ids = tuple(sorted(packet.packet_id for packet in batch.packets))
    failed_packet_ids = tuple(
        sorted(packet.packet_id for packet in batch.packets if not packet.complete)
    )
    source_pages = tuple(
        sorted(
            {
                page.pdf_page
                for inventory in (old, new)
                for page in inventory.document.pages
            }
        )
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
        section_ids=tuple(sorted({section.section_id for inventory in (old, new) for section in inventory.sections})),
        aligned_section_ids=tuple(aligned_section_ids),
        candidate_ids=tuple(candidate_ids),
        assessed_candidate_ids=tuple(assessed_candidate_ids),
        packet_ids=packet_ids,
        failed_packet_ids=failed_packet_ids,
    )


def _coverage_issues(
    old: DocumentInventory,
    new: DocumentInventory,
    batch: AssessmentBatch,
    alignments: Iterable[SectionAlignment],
    findings: tuple[AssessedFinding, ...],
) -> list[VerificationIssue]:
    issues: list[VerificationIssue] = []
    for inventory in (old, new):
        for page in inventory.document.pages:
            if page.extraction_status.value == "image_only":
                issues.append(
                    VerificationIssue(
                        code="image_only_page",
                        finding_id=None,
                        severity=Materiality.CRITICAL,
                        message=f"{inventory.document.source_filename} page {page.pdf_page} is image-only",
                    )
                )

    for packet in batch.packets:
        if not packet.complete:
            issues.append(
                VerificationIssue(
                    code="failed_packet",
                    finding_id=None,
                    severity=Materiality.CRITICAL,
                    message=f"assessment packet {packet.packet_id} is incomplete",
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

    for alignment in alignments:
        if alignment.status is AlignmentStatus.AMBIGUOUS and _alignment_has_benefit(old, new, alignment):
            issues.append(
                VerificationIssue(
                    code="unresolved_alignment",
                    finding_id=None,
                    severity=Materiality.CRITICAL,
                    message=f"benefit-bearing alignment {alignment.alignment_id} is ambiguous",
                )
            )
        if alignment.status in {AlignmentStatus.OLD_ONLY, AlignmentStatus.NEW_ONLY} and _alignment_has_benefit(
            old, new, alignment
        ):
            expected_change = (
                ChangeType.REMOVED
                if alignment.status is AlignmentStatus.OLD_ONLY
                else ChangeType.ADDED
            )
            relevant = any(
                finding.change_type is expected_change
                and "absence-search" in finding.detector_sources
                and _finding_touches_alignment(finding, alignment, old, new)
                for finding in findings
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


def _finding_touches_alignment(
    finding: AssessedFinding,
    alignment: SectionAlignment,
    old: DocumentInventory,
    new: DocumentInventory,
) -> bool:
    return bool(
        set(finding.old_evidence_ids + finding.new_evidence_ids).intersection(
            _alignment_evidence_ids(old, new, alignment)
        )
    )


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
    return re.search(r"\b(?:not|no|never|without)\s*$", prefix) is None


def _number_signature(value: str) -> tuple[str, ...]:
    values: list[str] = []
    for raw in _NUMBER_PATTERN.findall(value):
        try:
            number = Decimal(raw.replace(",", "")).normalize()
        except InvalidOperation:
            continue
        text = format(number, "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        values.append(text or "0")
    return tuple(values)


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
