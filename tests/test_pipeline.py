from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

import benefits_compare.pipeline as pipeline_module
from benefits_compare.assess import PacketBuildResult
from benefits_compare.contracts import (
    AssessmentPacket,
    ComparisonRequest,
    DataClassification,
    LlmPreflight,
    PacketResult,
    PipelineResult,
    RunStatus,
    SkippedAssessmentPacket,
)
from benefits_compare.pipeline import run_comparison
from benefits_compare.settings import HarnessSettings
from tests.fixtures.build_pdfs import build_table_pdf


class FakeOpenRouterRunner:
    def __init__(
        self,
        packet_result: Callable[[AssessmentPacket], PacketResult] | PacketResult,
        *,
        preflight: LlmPreflight | None = None,
    ) -> None:
        self.packet_result = packet_result
        self.preflight_result = preflight or LlmPreflight(
            complete=True,
            executable="openrouter",
            version="chat-completions",
            model="vendor/model",
            error_code=None,
        )
        self.calls: list[str] = []

    def preflight(self) -> LlmPreflight:
        self.calls.append("preflight")
        return self.preflight_result

    def run(self, packet: AssessmentPacket) -> PacketResult:
        self.calls.append(f"assess:{packet.packet_id}")
        if callable(self.packet_result):
            return self.packet_result(packet)
        return self.packet_result.model_copy(update={"packet_id": packet.packet_id})


def request_for_fixture_pair(tmp_path: Path, *, output: Path | None = None) -> ComparisonRequest:
    old = build_table_pdf(tmp_path)
    new = tmp_path / "new-table.pdf"
    new.write_bytes(old.read_bytes() + b"\n")
    return ComparisonRequest(
        old=str(old),
        new=str(new),
        output=str(output or (tmp_path / "out")),
        classification=DataClassification.APPROVED_INTERNAL,
        model="vendor/model",
    )


def settings_for_test(*, max_packet_chars: int = 40_000) -> HarnessSettings:
    return HarnessSettings(
        openrouter_api_key="test-key",
        openrouter_model="vendor/model",
        max_packet_chars=max_packet_chars,
    )


def valid_assessment(packet: AssessmentPacket) -> PacketResult:
    return PacketResult(
        packet_id=packet.packet_id,
        complete=True,
        findings=(),
        error_code=None,
        session_id="fake-session",
        stats={"requests": 1},
    )


def quota_failure(packet: AssessmentPacket) -> PacketResult:
    return PacketResult(
        packet_id=packet.packet_id,
        complete=False,
        findings=(),
        error_code="quota_exhausted",
        session_id="fake-session",
        stats={},
    )


def test_pipeline_runs_stages_in_order(tmp_path: Path) -> None:
    request = request_for_fixture_pair(tmp_path)
    runner = FakeOpenRouterRunner(valid_assessment)

    result = run_comparison(request, runner, settings=settings_for_test())

    assert result.stage_order == (
        "preflight",
        "ingest",
        "inventory",
        "align",
        "diff",
        "assess",
        "verify",
        "report",
    )
    assert result.run_status is RunStatus.COMPLETE
    assert [stage.name for stage in result.stages] == list(result.stage_order)
    assert runner.calls[0] == "preflight"
    assert (Path(request.output) / "run.json").is_file()


def test_model_failure_propagates_to_run_status(tmp_path: Path) -> None:
    request = request_for_fixture_pair(tmp_path)
    result = run_comparison(request, FakeOpenRouterRunner(quota_failure), settings=settings_for_test())

    assert result.run_status is RunStatus.INCOMPLETE
    assert result.assessment is not None
    assert result.assessment.complete is False
    assert result.assessment.packets[0].error_code == "quota_exhausted"
    assert result.verification is not None
    assert result.verification.complete is False


def test_pipeline_reports_skipped_oversized_packets_as_incomplete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = request_for_fixture_pair(tmp_path)
    skipped = SkippedAssessmentPacket(
        packet_id="packet:coverage:oversized",
        top_level_section="coverage",
        serialized_chars=50_000,
        max_serialized_chars=40_000,
        reason="max_serialized_chars_exceeded",
    )
    monkeypatch.setattr(
        pipeline_module,
        "build_packets_with_skips",
        lambda *_args, **_kwargs: PacketBuildResult(packets=(), skipped_packets=(skipped,)),
    )

    result = run_comparison(
        request,
        FakeOpenRouterRunner(valid_assessment),
        settings=settings_for_test(),
    )

    assert result.run_status is RunStatus.INCOMPLETE
    assert result.assessment is not None
    assert result.assessment.skipped_packets == (skipped,)
    assess_stage = next(stage for stage in result.stages if stage.name == "assess")
    assert assess_stage.error_code == "oversized_packet_skipped"
    assert result.metadata["settings"]["provider"] == "openrouter"
    assert result.metadata["settings"]["openrouter_model"] == "vendor/model"
    assert result.metadata["settings"]["max_packet_chars"] == 40_000
    assert result.verification is not None
    assert not result.verification.complete


def test_repeated_runs_are_structurally_equivalent(tmp_path: Path) -> None:
    request = request_for_fixture_pair(tmp_path)
    first = run_comparison(request, FakeOpenRouterRunner(valid_assessment), settings=settings_for_test())
    second = run_comparison(request, FakeOpenRouterRunner(valid_assessment), settings=settings_for_test())

    def structural_finding_view(result: PipelineResult) -> object:
        return (
            result.run_status,
            result.stage_order,
            tuple(result.candidates),
            tuple(result.verification.findings if result.verification else ()),
            tuple(result.verification.issues if result.verification else ()),
            result.verification.coverage if result.verification else None,
        )

    assert structural_finding_view(first) == structural_finding_view(second)


def test_input_rejection_precedes_output_artifacts(tmp_path: Path) -> None:
    output = tmp_path / "out"
    request = ComparisonRequest(
        old=str(tmp_path / "missing-old.pdf"),
        new=str(tmp_path / "missing-new.pdf"),
        output=str(output),
        classification=DataClassification.APPROVED_INTERNAL,
        model="vendor/model",
    )
    runner = FakeOpenRouterRunner(valid_assessment)

    result = run_comparison(request, runner, settings=settings_for_test())

    assert result.run_status is RunStatus.INCOMPLETE
    assert result.stages[0].name == "preflight"
    assert result.stages[0].error_code == "input_rejected"
    assert runner.calls == []
    assert not output.exists()
    recovery_dir = Path(result.metadata["recovery_dir"])
    assert recovery_dir.is_dir()
    assert recovery_dir != output
    assert result.metadata["failures"] == [{"stage": "preflight", "error_code": "input_rejected"}]


@pytest.mark.parametrize(
    "preflight",
    (
        LlmPreflight(
            complete=False,
            executable="openrouter",
            version=None,
            model="vendor/model",
            error_code="openrouter_unavailable",
        ),
        LlmPreflight(
            complete=True,
            executable="openrouter",
            version="chat-completions",
            model="other/model",
            error_code=None,
        ),
    ),
    ids=("failed", "model-mismatch"),
)
def test_failed_preflight_does_not_create_requested_output(
    tmp_path: Path, preflight: LlmPreflight
) -> None:
    request = request_for_fixture_pair(tmp_path)

    result = run_comparison(
        request,
        FakeOpenRouterRunner(valid_assessment, preflight=preflight),
        settings=settings_for_test(),
    )

    assert result.run_status is RunStatus.INCOMPLETE
    assert result.stages[-1].name == "preflight"
    assert result.stages[-1].error_code in {"openrouter_unavailable", "model_mismatch"}
    assert not Path(request.output).exists()
    assert "artifact_paths" not in result.metadata
    recovery_dir = Path(result.metadata["recovery_dir"])
    assert recovery_dir.is_dir()
    assert list(recovery_dir.glob("*.json"))


def test_stage_snapshots_are_recoverable_and_safe(tmp_path: Path) -> None:
    request = request_for_fixture_pair(tmp_path)
    result = run_comparison(request, FakeOpenRouterRunner(valid_assessment), settings=settings_for_test())

    snapshot_dir = Path(result.metadata["recovery_dir"])
    snapshots = sorted(snapshot_dir.glob("*.json"))
    assert snapshots
    assert {json.loads(path.read_text())["stage"] for path in snapshots} >= {
        "preflight",
        "report",
    }
    assert all("raw_response" not in path.read_text() for path in snapshots)


def test_keyboard_interrupt_writes_incomplete_recovery_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = request_for_fixture_pair(tmp_path)

    class InterruptingRunner(FakeOpenRouterRunner):
        def preflight(self) -> LlmPreflight:
            raise KeyboardInterrupt

    runner = InterruptingRunner(valid_assessment)

    with pytest.raises(KeyboardInterrupt):
        run_comparison(request, runner, settings=settings_for_test())

    recovery_dirs = list(tmp_path.glob(".benefits-compare-run-*"))
    assert recovery_dirs
    metadata = recovery_dirs[0] / "incomplete.json"
    assert metadata.is_file()
    assert json.loads(metadata.read_text())["run_status"] == "incomplete"


@pytest.mark.parametrize("interrupt_phase", ("fsync", "replace"))
def test_atomic_snapshot_cleanup_rethrows_keyboard_interrupt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, interrupt_phase: str
) -> None:
    target = tmp_path / "snapshot.json"

    def interrupt(_descriptor: int) -> None:
        raise KeyboardInterrupt

    if interrupt_phase == "fsync":
        monkeypatch.setattr(pipeline_module.os, "fsync", interrupt)
    else:

        def interrupt_replace(_source: Path, _destination: Path) -> None:
            raise KeyboardInterrupt

        monkeypatch.setattr(Path, "replace", interrupt_replace)

    with pytest.raises(KeyboardInterrupt):
        pipeline_module._write_json_atomic(target, {"stage": "verify"})

    assert not list(tmp_path.glob("*.tmp"))
    assert not list(tmp_path.glob(".*.tmp"))
