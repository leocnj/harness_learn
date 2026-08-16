from __future__ import annotations

import html
import json
import os
import re
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from benefits_compare.contracts import (
    ArtifactPaths,
    AssessedFinding,
    DocumentInventory,
    EvidenceStatus,
    Materiality,
    PipelineResult,
    RunStatus,
)

_MATERIALITY_ORDER = {
    Materiality.CRITICAL: 0,
    Materiality.HIGH: 1,
    Materiality.MEDIUM: 2,
    Materiality.LOW: 3,
}
_EVIDENCE_STATUS_ORDER = {
    EvidenceStatus.CONFLICTING: 0,
    EvidenceStatus.PARTIAL: 1,
    EvidenceStatus.MISSING: 2,
    EvidenceStatus.COMPLETE: 3,
}
_SENSITIVE_KEY_PREFIXES = (
    "access_token",
    "auth_token",
    "api_key",
    "api_token",
    "authorization",
    "bearer_token",
    "client_secret",
    "cookie",
    "credential",
    "credentials",
    "model_output",
    "model_response",
    "id_token",
    "oauth",
    "password",
    "prompt",
    "raw_output",
    "raw_response",
    "refresh_token",
    "response",
    "secret",
)
_SENSITIVE_EXACT_KEYS = {
    "access_token",
    "api",
    "auth_token",
    "api_key",
    "api_token",
    "authorization",
    "bearer_token",
    "bearer",
    "cookie",
    "credential",
    "credentials",
    "model_output",
    "model_response",
    "id_token",
    "oauth_token",
    "password",
    "prompt",
    "raw_output",
    "raw_response",
    "refresh_token",
    "response",
    "secret",
    "token",
}
_EVIDENCE_KEYS = {
    "context",
    "excerpt",
    "label",
    "new_value",
    "normalized_value",
    "old_value",
    "raw_value",
}
_MODEL_CONTEXT_KEYS = {
    "broker_impact",
    "error_code",
    "failure",
    "failures",
    "message",
    "model_stats",
    "model_text",
    "prompt",
    "settings",
    "stats",
    "verification_notes",
    "warning",
    "warnings",
    "versions",
}
_CREDENTIAL_PATTERNS = (
    re.compile(
        r"(?i)\b(?:[a-z0-9]+[_-])*api[_\s-]*key\s*[:=]\s*"
        r"[^,;\s]+"
    ),
    re.compile(
        r"(?i)\b(?:access|refresh|api|bearer|auth|id)[_\s-]*token\s*[:=]\s*"
        r"(?:bearer\s+)?[^,;\s]+"
    ),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+"),
    re.compile(r"(?i)\bclient[_\s-]*(?:secret|credentials?)\s*[:=]\s*[^;\n]*"),
    re.compile(
        r"(?i)\b(?:password|secret|authorization|cookie|cookies|"
        r"credential|credentials)\s*[:=]\s*[^;\n]*"
    ),
)
_MODEL_TEXT_PATTERNS = (
    *_CREDENTIAL_PATTERNS,
    re.compile(
        r"(?i)\b(?:raw(?:[_\s-]+model)?[_\s-]+(?:response|output)|"
        r"model[_\s-]+(?:response|output)|prompt)"
        r"\s*[:=]\s*[^;\n]*"
    ),
    re.compile(
        r"(?i)\b(?:response|token|authorization|cookie|cookies|secret|"
        r"password|(?:[a-z0-9]+)?credentials?)"
        r"\s*[:=]\s*[^;\n]*"
    ),
)
_DROP = object()
_REQUIRED_WARNING_MARKERS = (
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


def write_artifacts(result: PipelineResult, output_dir: Path) -> ArtifactPaths:
    """Write deterministic audit artifacts beneath ``output_dir``.

    Each output is written to a sibling temporary file, flushed and fsynced,
    then atomically replaced into place. Source PDFs are never opened or
    modified by the report writer.
    """

    root = _prepare_output_dir(output_dir)
    evidence_dir = _contained_path(root, "evidence")
    evidence_dir.mkdir(parents=True, exist_ok=True)

    findings_path = _contained_path(root, "findings.json")
    broker_review_path = _contained_path(root, "broker-review.md")
    run_path = _contained_path(root, "run.json")

    _write_json(findings_path, _findings_payload(result))
    _write_json(run_path, _run_payload(result))
    _write_evidence_artifacts(result, evidence_dir)
    _write_text(broker_review_path, _render_broker_review(result))

    return ArtifactPaths(
        findings=str(findings_path),
        broker_review=str(broker_review_path),
        run=str(run_path),
        evidence=str(evidence_dir),
    )


def _prepare_output_dir(output_dir: Path) -> Path:
    root = Path(output_dir).expanduser().resolve()
    if root.exists() and not root.is_dir():
        raise ValueError(f"output_dir is not a directory: {output_dir}")
    root.mkdir(parents=True, exist_ok=True)
    return root


def _contained_path(root: Path, relative: str) -> Path:
    candidate = (root / relative).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"artifact path escapes output directory: {relative}") from exc
    return candidate


def _write_json(path: Path, payload: object) -> None:
    safe_payload = _safe_json(payload, path=())
    text = json.dumps(safe_payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    _write_text(path, text)


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
        text=True,
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        temporary_path.replace(path)
        _fsync_directory(path.parent)
    except Exception:
        try:
            temporary_path.unlink()
        except FileNotFoundError:
            pass
        raise


def _fsync_directory(directory: Path) -> None:
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _findings_payload(result: PipelineResult) -> dict[str, object]:
    verified = _verified_findings(result)
    assessed = _assessment_findings(result)
    verified_by_id = {finding.finding_id: finding for finding in verified}
    assessed_by_id = {finding.finding_id: finding for finding in assessed}

    candidates_by_id = {candidate.finding_id: candidate for candidate in result.candidates}
    for finding in (*assessed, *verified):
        candidates_by_id.setdefault(finding.finding_id, finding)

    records: list[dict[str, object]] = []
    for finding_id in sorted(candidates_by_id):
        candidate = candidates_by_id[finding_id]
        record = _model_dump(candidate)
        status_finding = verified_by_id.get(finding_id) or assessed_by_id.get(finding_id)
        if status_finding is not None:
            record.update(_model_dump(status_finding))
            record["assessment_status"] = (
                "verified" if finding_id in verified_by_id else "assessed_unverified"
            )
        else:
            record["assessment_status"] = "candidate_only"
            for status_field in (
                "materiality",
                "broker_impact",
                "confidence",
                "evidence_status",
                "review_status",
                "model_packet_ids",
                "verification_notes",
            ):
                record.setdefault(status_field, None)
        records.append(record)

    return {
        "run_status": result.run_status.value,
        "complete": result.run_status is RunStatus.COMPLETE,
        "candidates": records,
        "findings": records,
        "assessment_findings": [_model_dump(finding) for finding in assessed],
        "verified_findings": [_model_dump(finding) for finding in verified],
        "verification_issues": [
            _model_dump(issue)
            for issue in (result.verification.issues if result.verification is not None else ())
        ],
    }


def _run_payload(result: PipelineResult) -> dict[str, object]:
    old_inventory = result.old_inventory
    new_inventory = result.new_inventory
    metadata = result.metadata
    coverage = result.verification.coverage if result.verification is not None else None

    stages = [_model_dump(stage) for stage in result.stages]
    stage_warnings = [
        f"{stage['name']}: {warning}" for stage in stages for warning in stage.get("warnings", ())
    ]
    stage_failures = [
        f"{stage['name']}: {stage['error_code']}" for stage in stages if stage.get("error_code")
    ]
    warnings = [
        *stage_warnings,
        *_inventory_warnings(old_inventory, "old"),
        *_inventory_warnings(new_inventory, "new"),
    ]
    failures = list(stage_failures)

    packets: list[dict[str, object]] = []
    skipped_packets: list[dict[str, object]] = []
    if result.assessment is not None:
        for packet in sorted(result.assessment.packets, key=lambda item: item.packet_id):
            packets.append(
                {
                    "packet_id": packet.packet_id,
                    "complete": packet.complete,
                    "warnings": list(packet.warnings),
                    "error_code": packet.error_code,
                    "session_id": packet.session_id,
                    "stats": _safe_json(
                        packet.stats,
                        path=("model_stats", "packets", packet.packet_id, "stats"),
                    ),
                }
            )
            warnings.extend(f"packet {packet.packet_id}: {warning}" for warning in packet.warnings)
            if not packet.complete or packet.error_code:
                failures.append(f"packet {packet.packet_id}: {packet.error_code or 'incomplete'}")
        for packet in sorted(result.assessment.skipped_packets, key=lambda item: item.packet_id):
            skipped_packets.append(_model_dump(packet))
            failures.append(f"packet {packet.packet_id}: skipped ({packet.reason})")
    model_stats = {"packets": packets, "skipped_packets": skipped_packets}

    verification_issues = result.verification.issues if result.verification is not None else ()
    for issue in verification_issues:
        if issue.severity in {Materiality.LOW, Materiality.MEDIUM}:
            warnings.append(f"{issue.code}: {issue.message}")
        else:
            failures.append(f"{issue.code}: {issue.message}")

    return {
        "run_status": result.run_status.value,
        "classification": result.request.classification.value,
        "input_hashes": {
            side: inventory.document.source_sha256
            for side, inventory in (("old", old_inventory), ("new", new_inventory))
            if inventory is not None
        },
        "request": {
            "old": result.request.old,
            "new": result.request.new,
            "output": result.request.output,
            "model": result.request.model,
        },
        "stage_order": list(result.stage_order),
        "stages": stages,
        "versions": _safe_json(metadata.get("versions", {}), path=("versions",)),
        "settings": _safe_json(
            metadata.get("settings", {"model": result.request.model}),
            path=("settings",),
        ),
        "coverage": _model_dump(coverage) if coverage is not None else {},
        "warnings": sorted(set(warnings)),
        "failures": sorted(set(failures)),
        "model_stats": model_stats,
    }


def _inventory_warnings(inventory: DocumentInventory | None, side: str) -> list[str]:
    if inventory is None:
        return []
    warnings = [f"{side} inventory: {warning}" for warning in inventory.warnings]
    warnings.extend(f"{side} document: {warning}" for warning in inventory.document.warnings)
    warnings.extend(
        f"{side} page {page.pdf_page}: {warning}"
        for page in inventory.document.pages
        for warning in page.warnings
    )
    return warnings


def _write_evidence_artifacts(result: PipelineResult, evidence_dir: Path) -> None:
    inventories = (("old", result.old_inventory), ("new", result.new_inventory))
    pages: dict[str, object] = {}
    evidence: dict[str, object] = {}
    tables: dict[str, list[dict[str, object]]] = {"old": [], "new": []}
    for side, inventory in inventories:
        if inventory is None:
            pages[side] = {"document": None, "pages": []}
            evidence[side] = []
            continue
        pages[side] = {
            "document": {
                "source_filename": inventory.document.source_filename,
                "source_sha256": inventory.document.source_sha256,
                "page_count": inventory.document.page_count,
                "complete": inventory.document.complete,
                "warnings": list(inventory.document.warnings),
            },
            "pages": [
                _model_dump(page)
                for page in sorted(inventory.document.pages, key=lambda item: item.pdf_page)
            ],
        }
        evidence[side] = [
            _model_dump(item)
            for item in sorted(inventory.evidence, key=lambda item: item.evidence_id)
        ]
        for page in sorted(inventory.document.pages, key=lambda item: item.pdf_page):
            for table in sorted(page.tables, key=lambda item: item.table_id):
                tables[side].append(
                    {
                        "source_filename": inventory.document.source_filename,
                        "source_sha256": inventory.document.source_sha256,
                        "pdf_page": page.pdf_page,
                        **_model_dump(table),
                    }
                )

    alignments = sorted(
        (_model_dump(alignment) for alignment in result.alignments),
        key=lambda item: item["alignment_id"],
    )
    absence_searches = [
        {
            "alignment_id": alignment["alignment_id"],
            "old_section_id": alignment["old_section_id"],
            "new_section_id": alignment["new_section_id"],
            "search_terms": alignment["absence_search_terms"],
        }
        for alignment in alignments
        if alignment["absence_search_terms"]
    ]

    _write_json(_contained_path(evidence_dir, "pages.json"), pages)
    _write_json(_contained_path(evidence_dir, "tables.json"), tables)
    _write_json(_contained_path(evidence_dir, "evidence.json"), evidence)
    _write_json(_contained_path(evidence_dir, "alignments.json"), alignments)
    _write_json(_contained_path(evidence_dir, "absence-searches.json"), absence_searches)


def _render_broker_review(result: PipelineResult) -> str:
    status = result.run_status.value.upper()
    lines = [f"# Run status: {status}", "", "## Coverage"]
    coverage = result.verification.coverage if result.verification is not None else None
    if coverage is None:
        lines.append("- Coverage: unavailable")
    else:
        lines.extend(
            (
                f"- Source pages: {', '.join(str(page) for page in coverage.source_pages) or 'none'}",
                f"- Processed pages: {', '.join(str(page) for page in coverage.processed_pages) or 'none'}",
                f"- Sections: {len(coverage.section_ids)} ({', '.join(coverage.section_ids) or 'none'})",
                f"- Aligned sections: {len(coverage.aligned_section_ids)}",
                f"- Deterministic candidates: {len(coverage.candidate_ids)}",
                f"- Assessed candidates: {len(coverage.assessed_candidate_ids)}",
                f"- Packets: {len(coverage.packet_ids)}",
                f"- Failed packets: {len(coverage.failed_packet_ids)}",
                f"- Skipped packets: {len(coverage.skipped_packet_ids)}",
            )
        )

    lines.extend(
        (
            "",
            "> Internal broker review only. Confirm every finding before external reuse.",
            "> Benefits booklets are summaries; governing plan documents control where they differ.",
        )
    )
    findings = sorted(_verified_findings(result), key=_finding_sort_key)
    if findings:
        for finding in findings:
            lines.extend(_render_finding(finding, result))
    elif (
        result.run_status is RunStatus.COMPLETE
        and result.verification is not None
        and result.verification.complete
    ):
        lines.extend(("", "No material changes found."))
    elif result.run_status is RunStatus.COMPLETE_WITH_WARNINGS:
        lines.extend(
            (
                "",
                "No verified material findings are available; review run warnings before disposition.",
            )
        )
    else:
        lines.extend(
            ("", "No verified material findings are available because the run is incomplete.")
        )
    return "\n".join(lines) + "\n"


def _render_finding(finding: AssessedFinding, result: PipelineResult) -> list[str]:
    lines = [
        "",
        f"### {_md(finding.materiality.value.title())} finding: {_md(finding.finding_id)}",
        "",
        f"- Category: {_md(finding.benefit_category)}",
        f"- Change type: {_md(finding.change_type.value)}",
        f"- Old value: {_md(finding.old_value, mode='evidence')}",
        f"- New value: {_md(finding.new_value, mode='evidence')}",
        f"- Affected population: {_md(finding.affected_population)}",
        f"- Potential impact: {_md(finding.broker_impact, mode='model')}",
        f"- Evidence pages: {_md(_evidence_pages(finding, result))}",
        f"- Confidence: {finding.confidence:.3f}",
        f"- Evidence status: {_md(finding.evidence_status.value)}",
        "- Broker disposition: [ ] Confirm  [ ] Reject  [ ] Escalate",
    ]
    lines.extend(_render_evidence(finding, result))
    return lines


def _render_evidence(finding: AssessedFinding, result: PipelineResult) -> list[str]:
    lines: list[str] = []
    for side, evidence_ids, inventory in (
        ("old", finding.old_evidence_ids, result.old_inventory),
        ("new", finding.new_evidence_ids, result.new_inventory),
    ):
        if inventory is None:
            continue
        by_id = {item.evidence_id: item for item in inventory.evidence}
        for evidence_id in sorted(evidence_ids):
            evidence = by_id.get(evidence_id)
            if evidence is None:
                continue
            lines.append(
                f"  - {_md(side)} evidence {_md(evidence.evidence_id)}: "
                f"{_md(evidence.source_filename)} p. {evidence.pdf_page} — "
                f"{_md(evidence.excerpt, mode='evidence')}"
            )
    return lines


def _evidence_pages(finding: AssessedFinding, result: PipelineResult) -> str:
    entries: list[str] = []
    for side, evidence_ids, inventory in (
        ("old", finding.old_evidence_ids, result.old_inventory),
        ("new", finding.new_evidence_ids, result.new_inventory),
    ):
        if inventory is None:
            continue
        by_id = {item.evidence_id: item for item in inventory.evidence}
        for evidence_id in sorted(evidence_ids):
            evidence = by_id.get(evidence_id)
            if evidence is None:
                continue
            printed = f", printed {evidence.printed_page}" if evidence.printed_page else ""
            entries.append(f"{side} {evidence.source_filename} p. {evidence.pdf_page}{printed}")
    return "; ".join(entries) or "none cited"


def _finding_sort_key(finding: AssessedFinding) -> tuple[int, int, float, str]:
    return (
        _MATERIALITY_ORDER[finding.materiality],
        _EVIDENCE_STATUS_ORDER[finding.evidence_status],
        finding.confidence,
        finding.finding_id,
    )


def _verified_findings(result: PipelineResult) -> tuple[AssessedFinding, ...]:
    if result.verification is None:
        return ()
    return tuple(result.verification.findings)


def _assessment_findings(result: PipelineResult) -> tuple[AssessedFinding, ...]:
    if result.assessment is None:
        return ()
    return tuple(result.assessment.findings)


def _model_dump(value: Any) -> dict[str, Any]:
    dumped = _safe_json(value.model_dump(mode="json"), path=())
    return dumped if isinstance(dumped, dict) else {}


def _safe_json(value: Any, *, path: tuple[str, ...]) -> Any:
    if path and _is_sensitive_key(path[-1]):
        return _DROP
    if hasattr(value, "model_dump") and callable(value.model_dump):
        return _safe_json(value.model_dump(mode="json"), path=path)
    if isinstance(value, Mapping):
        safe_mapping: dict[str, Any] = {}
        for item_key, item_value in value.items():
            safe_value = _safe_json(item_value, path=(*path, str(item_key)))
            if safe_value is not _DROP:
                safe_mapping[str(item_key)] = safe_value
        return safe_mapping
    if isinstance(value, (list, tuple)):
        return [_safe_json(item, path=path) for item in value]
    if isinstance(value, Path):
        return str(value)
    if hasattr(value, "value") and isinstance(value.value, str):
        return _sanitize_text(value.value, _text_mode(path))
    if isinstance(value, str):
        return _sanitize_text(value, _text_mode(path))
    return value


def _is_sensitive_key(key: str) -> bool:
    normalized = _normalize_key(key)
    if normalized in _SENSITIVE_EXACT_KEYS:
        return True
    return any(
        normalized.startswith(f"{part}_") or normalized.endswith(f"_{part}")
        for part in _SENSITIVE_KEY_PREFIXES
    )


def _normalize_key(key: str) -> str:
    separated = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", key)
    return re.sub(r"[^a-z0-9]+", "_", separated.lower()).strip("_")


def _text_mode(path: tuple[str, ...]) -> str:
    normalized_path = tuple(_normalize_key(part) for part in path)
    if any(part in _EVIDENCE_KEYS for part in normalized_path):
        return "evidence"
    if any(part in _MODEL_CONTEXT_KEYS for part in normalized_path):
        return "model"
    return "ordinary"


def _sanitize_text(value: str, mode: str) -> str:
    patterns = _MODEL_TEXT_PATTERNS if mode == "model" else _CREDENTIAL_PATTERNS
    sanitized = value
    for pattern in patterns:
        sanitized = pattern.sub("[REDACTED]", sanitized)
    return sanitized


def _md(value: object, *, mode: str = "ordinary") -> str:
    if value is None:
        return "—"
    text = _sanitize_text(str(value), mode).replace("\\", "\\\\")
    text = text.replace("\r", " ").replace("\n", " ")
    text = html.escape(text, quote=False).replace("`", "&#96;")
    for character in ("[", "]", "(", ")", "*", "_", "~", "#", "|"):
        text = text.replace(character, f"\\{character}")
    return text
