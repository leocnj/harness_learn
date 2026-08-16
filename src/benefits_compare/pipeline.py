from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Protocol

from benefits_compare.align import align_inventories
from benefits_compare.assess import (
    AssessmentRunner,
    assess_packets,
    build_packets_with_skips,
)
from benefits_compare.contracts import (
    AssessmentBatch,
    ComparisonRequest,
    DocumentInventory,
    GeminiPreflight,
    PipelineResult,
    RunStatus,
    StageRecord,
    VerificationResult,
)
from benefits_compare.diff import detect_changes
from benefits_compare.ingest import IngestError, extract_pdf
from benefits_compare.inventory import build_inventory
from benefits_compare.privacy import inspect_inputs
from benefits_compare.report import write_artifacts
from benefits_compare.settings import PINNED_GEMINI_MODEL, HarnessSettings
from benefits_compare.verify import verify_findings

STAGE_ORDER = (
    "preflight",
    "ingest",
    "inventory",
    "align",
    "diff",
    "assess",
    "verify",
    "report",
)


class PreflightRunner(AssessmentRunner, Protocol):
    def preflight(self) -> GeminiPreflight: ...


def run_comparison(
    request: ComparisonRequest,
    runner: PreflightRunner,
    settings: HarnessSettings | None = None,
) -> PipelineResult:
    """Run the bounded comparison stages once and persist a final report.

    Input approval and Gemini preflight are deliberately completed before the
    requested output directory is created. Once approved, a recoverable,
    process-local run directory receives a small snapshot after every stage.
    Snapshots contain only statuses, counts, hashes, and stable error codes;
    model prompts and responses are never copied into them.
    """

    effective_settings = settings or HarnessSettings()
    stages: list[StageRecord] = []
    failures: list[dict[str, str]] = []
    recovery_dir: Path | None = None
    old_inventory: DocumentInventory | None = None
    new_inventory: DocumentInventory | None = None
    alignments: tuple[Any, ...] = ()
    candidates: tuple[Any, ...] = ()
    assessment: AssessmentBatch | None = None
    verification: VerificationResult | None = None
    metadata: dict[str, Any] = {
        "settings": _settings_metadata(request, effective_settings),
        "versions": {},
        "failures": failures,
    }

    try:
        approval = inspect_inputs(
            Path(request.old),
            Path(request.new),
            request.classification,
        )
        output_error = _output_validation_error(Path(request.output))
        if not approval.approved:
            return _preflight_rejection(
                request,
                stages,
                metadata,
                "input_rejected",
                approval.blocking_reasons,
            )
        if output_error is not None:
            return _preflight_rejection(request, stages, metadata, output_error, ())
        if request.model != PINNED_GEMINI_MODEL:
            return _preflight_rejection(request, stages, metadata, "model_mismatch", ())

        recovery_dir = _create_recovery_dir(Path(request.output))
        metadata["recovery_dir"] = str(recovery_dir)
        metadata["input_hashes"] = dict(approval.input_hashes)

        try:
            preflight = runner.preflight()
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            error_code = _stage_error_code("preflight", exc)
            failures.append(_failure("preflight", error_code))
            _record_stage(
                stages,
                recovery_dir,
                "preflight",
                RunStatus.INCOMPLETE,
                error_code=error_code,
                snapshot={"approval": "approved"},
            )
            return _preflight_result(request, stages, metadata)

        version_key = (
            "antigravity_cli" if effective_settings.provider == "antigravity" else "gemini_cli"
        )
        metadata["versions"] = {version_key: preflight.version or "unknown"}
        if not preflight.complete:
            error_code = preflight.error_code or "preflight_failed"
            failures.append(_failure("preflight", error_code))
            _record_stage(
                stages,
                recovery_dir,
                "preflight",
                RunStatus.INCOMPLETE,
                warnings=preflight.warnings,
                error_code=error_code,
                snapshot={"approval": "approved"},
            )
            return _preflight_result(request, stages, metadata)
        if preflight.model is not None and preflight.model != request.model:
            failures.append(_failure("preflight", "model_mismatch"))
            _record_stage(
                stages,
                recovery_dir,
                "preflight",
                RunStatus.INCOMPLETE,
                error_code="model_mismatch",
                snapshot={"approval": "approved"},
            )
            return _preflight_result(request, stages, metadata)

        _record_stage(
            stages,
            recovery_dir,
            "preflight",
            RunStatus.COMPLETE_WITH_WARNINGS if preflight.warnings else RunStatus.COMPLETE,
            warnings=preflight.warnings,
            snapshot={"approval": "approved"},
        )

        try:
            old_document = extract_pdf(Path(request.old))
            new_document = extract_pdf(Path(request.new))
        except (IngestError, OSError, RuntimeError, TypeError, ValueError) as exc:
            error_code = _stage_error_code("ingest", exc)
            failures.append(_failure("ingest", error_code))
            _record_stage(
                stages,
                recovery_dir,
                "ingest",
                RunStatus.INCOMPLETE,
                error_code=error_code,
            )
            return _write_incomplete_report(
                request,
                stages,
                metadata,
                old_inventory,
                new_inventory,
                alignments,
                candidates,
                assessment,
                verification,
                recovery_dir,
            )

        ingest_warnings = (*old_document.warnings, *new_document.warnings)
        ingest_status = (
            RunStatus.INCOMPLETE
            if not old_document.complete or not new_document.complete
            else RunStatus.COMPLETE_WITH_WARNINGS
            if ingest_warnings
            else RunStatus.COMPLETE
        )
        _record_stage(
            stages,
            recovery_dir,
            "ingest",
            ingest_status,
            warnings=ingest_warnings,
            error_code="required_coverage_missing"
            if ingest_status is RunStatus.INCOMPLETE
            else None,
            snapshot={
                "old_pages": old_document.page_count,
                "new_pages": new_document.page_count,
            },
        )
        if ingest_status is RunStatus.INCOMPLETE:
            failures.append(_failure("ingest", "required_coverage_missing"))
            return _write_incomplete_report(
                request,
                stages,
                metadata,
                old_inventory,
                new_inventory,
                alignments,
                candidates,
                assessment,
                verification,
                recovery_dir,
            )

        try:
            old_inventory = build_inventory(old_document)
            new_inventory = build_inventory(new_document)
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            error_code = _stage_error_code("inventory", exc)
            failures.append(_failure("inventory", error_code))
            _record_stage(
                stages,
                recovery_dir,
                "inventory",
                RunStatus.INCOMPLETE,
                error_code=error_code,
            )
            return _write_incomplete_report(
                request,
                stages,
                metadata,
                old_inventory,
                new_inventory,
                alignments,
                candidates,
                assessment,
                verification,
                recovery_dir,
            )

        inventory_warnings = _inventory_warnings(old_inventory, "old") + _inventory_warnings(
            new_inventory, "new"
        )
        inventory_incomplete = (
            not old_inventory.document.complete or not new_inventory.document.complete
        )
        _record_stage(
            stages,
            recovery_dir,
            "inventory",
            (
                RunStatus.INCOMPLETE
                if inventory_incomplete
                else RunStatus.COMPLETE_WITH_WARNINGS
                if inventory_warnings
                else RunStatus.COMPLETE
            ),
            warnings=tuple(inventory_warnings),
            error_code="required_coverage_missing" if inventory_incomplete else None,
            snapshot={
                "old_sections": len(old_inventory.sections),
                "new_sections": len(new_inventory.sections),
                "old_facts": len(old_inventory.facts),
                "new_facts": len(new_inventory.facts),
            },
        )
        if inventory_incomplete:
            failures.append(_failure("inventory", "required_coverage_missing"))
            return _write_incomplete_report(
                request,
                stages,
                metadata,
                old_inventory,
                new_inventory,
                alignments,
                candidates,
                assessment,
                verification,
                recovery_dir,
            )

        try:
            alignments = tuple(align_inventories(old_inventory, new_inventory))
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            error_code = _stage_error_code("align", exc)
            failures.append(_failure("align", error_code))
            _record_stage(
                stages, recovery_dir, "align", RunStatus.INCOMPLETE, error_code=error_code
            )
            return _write_incomplete_report(
                request,
                stages,
                metadata,
                old_inventory,
                new_inventory,
                alignments,
                candidates,
                assessment,
                verification,
                recovery_dir,
            )
        _record_stage(
            stages,
            recovery_dir,
            "align",
            RunStatus.COMPLETE,
            snapshot={"alignments": len(alignments)},
        )

        try:
            candidates = tuple(detect_changes(old_inventory, new_inventory, alignments))
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            error_code = _stage_error_code("diff", exc)
            failures.append(_failure("diff", error_code))
            _record_stage(stages, recovery_dir, "diff", RunStatus.INCOMPLETE, error_code=error_code)
            return _write_incomplete_report(
                request,
                stages,
                metadata,
                old_inventory,
                new_inventory,
                alignments,
                candidates,
                assessment,
                verification,
                recovery_dir,
            )
        _record_stage(
            stages,
            recovery_dir,
            "diff",
            RunStatus.COMPLETE,
            snapshot={"candidates": len(candidates)},
        )

        try:
            packet_build = build_packets_with_skips(
                old_inventory,
                new_inventory,
                alignments,
                candidates,
                max_serialized_chars=effective_settings.max_packet_chars,
            )
            assessment = assess_packets(
                packet_build.packets,
                runner,
                max_serialized_chars=effective_settings.max_packet_chars,
                skipped_packets=packet_build.skipped_packets,
            )
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            error_code = _stage_error_code("assess", exc)
            failures.append(_failure("assess", error_code))
            _record_stage(
                stages, recovery_dir, "assess", RunStatus.INCOMPLETE, error_code=error_code
            )
            return _write_incomplete_report(
                request,
                stages,
                metadata,
                old_inventory,
                new_inventory,
                alignments,
                candidates,
                assessment,
                verification,
                recovery_dir,
            )
        assessment_warnings = tuple(
            warning for packet in assessment.packets for warning in packet.warnings
        ) + tuple(f"{packet.packet_id}: {packet.reason}" for packet in assessment.skipped_packets)
        assessment_error_code = next(
            (packet.error_code for packet in assessment.packets if packet.error_code), None
        )
        if assessment.skipped_packets:
            assessment_error_code = "oversized_packet_skipped"
            failures.append(_failure("assess", assessment_error_code))
        _record_stage(
            stages,
            recovery_dir,
            "assess",
            (
                RunStatus.INCOMPLETE
                if not assessment.complete
                else RunStatus.COMPLETE_WITH_WARNINGS
                if assessment_warnings
                else RunStatus.COMPLETE
            ),
            warnings=assessment_warnings,
            error_code=assessment_error_code if not assessment.complete else None,
            snapshot={
                "packets": len(assessment.packets),
                "findings": len(assessment.findings),
                "skipped_packets": len(assessment.skipped_packets),
            },
        )

        try:
            verification = verify_findings(old_inventory, new_inventory, assessment)
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            error_code = _stage_error_code("verify", exc)
            failures.append(_failure("verify", error_code))
            _record_stage(
                stages, recovery_dir, "verify", RunStatus.INCOMPLETE, error_code=error_code
            )
            return _write_incomplete_report(
                request,
                stages,
                metadata,
                old_inventory,
                new_inventory,
                alignments,
                candidates,
                assessment,
                verification,
                recovery_dir,
            )
        verification_warnings = tuple(
            issue.message
            for issue in verification.issues
            if issue.severity.value in {"low", "medium"}
        )
        _record_stage(
            stages,
            recovery_dir,
            "verify",
            (
                RunStatus.INCOMPLETE
                if not verification.complete
                else RunStatus.COMPLETE_WITH_WARNINGS
                if verification_warnings
                else RunStatus.COMPLETE
            ),
            warnings=verification_warnings,
            error_code=None if verification.complete else "verification_incomplete",
            snapshot={
                "findings": len(verification.findings),
                "issues": len(verification.issues),
                "assessed_candidates": len(verification.coverage.assessed_candidate_ids),
                "candidates": len(verification.coverage.candidate_ids),
            },
        )

        return _write_incomplete_report(
            request,
            stages,
            metadata,
            old_inventory,
            new_inventory,
            alignments,
            candidates,
            assessment,
            verification,
            recovery_dir,
            force_status=None,
        )
    except KeyboardInterrupt:
        if recovery_dir is None:
            recovery_dir = _create_recovery_dir(Path(request.output))
        _write_interrupt_metadata(recovery_dir, stages)
        raise


def _write_incomplete_report(
    request: ComparisonRequest,
    stages: list[StageRecord],
    metadata: dict[str, Any],
    old_inventory: DocumentInventory | None,
    new_inventory: DocumentInventory | None,
    alignments: tuple[Any, ...],
    candidates: tuple[Any, ...],
    assessment: AssessmentBatch | None,
    verification: VerificationResult | None,
    recovery_dir: Path | None,
    *,
    force_status: RunStatus | None = None,
) -> PipelineResult:
    status = force_status or _derive_status(stages, assessment, verification)
    output_root = Path(request.output).expanduser().resolve()
    metadata["artifact_paths"] = _expected_artifact_paths(output_root)
    stages.append(StageRecord(name="report", status=status, warnings=(), error_code=None))
    result = _result(
        request,
        status,
        stages,
        metadata,
        old_inventory,
        new_inventory,
        alignments,
        candidates,
        assessment,
        verification,
    )
    report_error: str | None = None
    try:
        paths = write_artifacts(result, output_root)
        metadata["artifact_paths"] = paths.model_dump(mode="json")
        metadata["artifacts_written"] = True
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        report_error = _stage_error_code("report", exc)
        metadata.pop("artifact_paths", None)
        metadata.pop("artifacts_written", None)
        metadata.setdefault("failures", []).append(_failure("report", report_error))
        status = RunStatus.INCOMPLETE
    if report_error is None:
        _write_stage_snapshot(
            recovery_dir,
            stages[-1],
            {"artifacts_written": True},
        )
    else:
        stages[-1] = StageRecord(
            name="report",
            status=RunStatus.INCOMPLETE,
            warnings=(),
            error_code=report_error,
        )
        _write_stage_snapshot(recovery_dir, stages[-1], {"artifacts_written": False})
    return _result(
        request,
        status,
        stages,
        metadata,
        old_inventory,
        new_inventory,
        alignments,
        candidates,
        assessment,
        verification,
    )


def _preflight_rejection(
    request: ComparisonRequest,
    stages: list[StageRecord],
    metadata: dict[str, Any],
    error_code: str,
    warnings: tuple[str, ...],
) -> PipelineResult:
    metadata.setdefault("failures", []).append(_failure("preflight", error_code))
    recovery_dir = _create_recovery_dir(Path(request.output), use_output_parent=False)
    metadata["recovery_dir"] = str(recovery_dir)
    _record_stage(
        stages,
        recovery_dir,
        "preflight",
        RunStatus.INCOMPLETE,
        warnings=warnings,
        error_code=error_code,
    )
    return _preflight_result(request, stages, metadata)


def _preflight_result(
    request: ComparisonRequest,
    stages: list[StageRecord],
    metadata: Mapping[str, Any],
) -> PipelineResult:
    return _result(
        request,
        RunStatus.INCOMPLETE,
        stages,
        metadata,
        None,
        None,
        (),
        (),
        None,
        None,
    )


def _result(
    request: ComparisonRequest,
    status: RunStatus,
    stages: list[StageRecord],
    metadata: Mapping[str, Any],
    old_inventory: DocumentInventory | None,
    new_inventory: DocumentInventory | None,
    alignments: tuple[Any, ...],
    candidates: tuple[Any, ...],
    assessment: AssessmentBatch | None,
    verification: VerificationResult | None,
) -> PipelineResult:
    return PipelineResult(
        request=request,
        run_status=status,
        stage_order=STAGE_ORDER,
        stages=tuple(stages),
        old_inventory=old_inventory,
        new_inventory=new_inventory,
        alignments=tuple(alignments),
        candidates=tuple(candidates),
        assessment=assessment,
        verification=verification,
        metadata=dict(metadata),
    )


def _derive_status(
    stages: list[StageRecord],
    assessment: AssessmentBatch | None,
    verification: VerificationResult | None,
) -> RunStatus:
    if any(stage.status is RunStatus.INCOMPLETE for stage in stages):
        return RunStatus.INCOMPLETE
    if assessment is None or not assessment.complete:
        return RunStatus.INCOMPLETE
    if verification is None or not verification.complete:
        return RunStatus.INCOMPLETE
    if any(stage.status is RunStatus.COMPLETE_WITH_WARNINGS for stage in stages):
        return RunStatus.COMPLETE_WITH_WARNINGS
    return RunStatus.COMPLETE


def _record_stage(
    stages: list[StageRecord],
    recovery_dir: Path | None,
    name: str,
    status: RunStatus,
    *,
    warnings: tuple[str, ...] = (),
    error_code: str | None = None,
    snapshot: Mapping[str, Any] | None = None,
) -> None:
    stage = StageRecord(
        name=name,
        status=status,
        warnings=tuple(warnings),
        error_code=error_code,
    )
    stages.append(stage)
    _write_stage_snapshot(recovery_dir, stage, snapshot or {}, sequence=len(stages))


def _write_stage_snapshot(
    recovery_dir: Path | None,
    stage: StageRecord,
    snapshot: Mapping[str, Any],
    *,
    sequence: int | None = None,
) -> None:
    if recovery_dir is None:
        return
    ordinal = sequence or len(list(recovery_dir.glob("*.json"))) + 1
    payload = {
        "stage": stage.name,
        "status": stage.status.value,
        "warnings": list(stage.warnings),
        "error_code": stage.error_code,
        "snapshot": dict(snapshot),
    }
    _write_json_atomic(recovery_dir / f"{ordinal:02d}-{stage.name}.json", payload)


def _create_recovery_dir(output: Path, *, use_output_parent: bool = True) -> Path:
    parent = output.expanduser().resolve().parent
    directory = parent if use_output_parent and parent.is_dir() else None
    return Path(tempfile.mkdtemp(prefix=".benefits-compare-run-", dir=directory))


def _write_interrupt_metadata(recovery_dir: Path, stages: list[StageRecord]) -> None:
    payload = {
        "run_status": RunStatus.INCOMPLETE.value,
        "reason": "keyboard_interrupt",
        "completed_stages": [stage.name for stage in stages],
    }
    _write_json_atomic(recovery_dir / "incomplete.json", payload)


def _write_json_atomic(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent, text=True
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        temporary_path.replace(path)
        directory_descriptor = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_descriptor)
        finally:
            os.close(directory_descriptor)
    except BaseException:
        _cleanup_temporary_files(path.parent)
        raise


def _cleanup_temporary_files(directory: Path) -> None:
    temporary_paths = {*directory.glob("*.tmp"), *directory.glob(".*.tmp")}
    for temporary_path in temporary_paths:
        try:
            temporary_path.unlink()
        except OSError:
            continue


def _expected_artifact_paths(output: Path) -> dict[str, str]:
    return {
        "findings": str(output / "findings.json"),
        "broker_review": str(output / "broker-review.md"),
        "run": str(output / "run.json"),
        "evidence": str(output / "evidence"),
    }


def _settings_metadata(
    request: ComparisonRequest,
    settings: HarnessSettings | None,
) -> dict[str, Any]:
    if settings is None:
        return {"gemini_model": request.model}
    return {
        "provider": settings.provider,
        "antigravity_executable": settings.antigravity_executable,
        "antigravity_model": settings.antigravity_model,
        "gemini_executable": settings.gemini_executable,
        "gemini_model": settings.gemini_model,
        "minimum_antigravity_version": str(settings.minimum_antigravity_version),
        "minimum_gemini_version": str(settings.minimum_gemini_version),
        "packet_timeout_seconds": settings.packet_timeout_seconds,
        "max_packet_attempts": settings.max_packet_attempts,
        "max_packet_chars": settings.max_packet_chars,
        "allow_paid_overage": settings.allow_paid_overage,
    }


def _output_validation_error(output: Path) -> str | None:
    if output.exists() and not output.is_dir():
        return "output_not_directory"
    return None


def _failure(stage: str, error_code: str) -> dict[str, str]:
    return {"stage": stage, "error_code": error_code}


def _stage_error_code(stage: str, exc: Exception) -> str:
    if stage == "ingest" and isinstance(exc, IngestError):
        return "ingest_error"
    return f"{stage}_failed"


def _inventory_warnings(inventory: DocumentInventory, side: str) -> list[str]:
    warnings = [f"{side} inventory: {warning}" for warning in inventory.warnings]
    warnings.extend(f"{side} document: {warning}" for warning in inventory.document.warnings)
    warnings.extend(
        f"{side} page {page.pdf_page}: {warning}"
        for page in inventory.document.pages
        for warning in page.warnings
    )
    return warnings
