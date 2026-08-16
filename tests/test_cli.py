from __future__ import annotations

from pathlib import Path

from benefits_compare.antigravity_cli import AntigravityCliRunner
from benefits_compare.cli import build_runner, main
from benefits_compare.contracts import (
    AssessmentBatch,
    ComparisonRequest,
    DataClassification,
    PipelineResult,
    RunStatus,
    StageRecord,
)
from benefits_compare.settings import HarnessSettings


def valid_args(tmp_path: Path) -> list[str]:
    return [
        "--old",
        str(tmp_path / "old.pdf"),
        "--new",
        str(tmp_path / "new.pdf"),
        "--output",
        str(tmp_path / "out"),
        "--data-classification",
        "approved-internal",
    ]


def incomplete_result(tmp_path: Path) -> PipelineResult:
    request = ComparisonRequest(
        old=str(tmp_path / "old.pdf"),
        new=str(tmp_path / "new.pdf"),
        output=str(tmp_path / "out"),
        classification=DataClassification.APPROVED_INTERNAL,
        model="gemini-3.5-flash",
    )
    return PipelineResult(
        request=request,
        run_status=RunStatus.INCOMPLETE,
        stage_order=("preflight",),
        stages=(),
        old_inventory=None,
        new_inventory=None,
        alignments=(),
        candidates=(),
        assessment=AssessmentBatch(packets=(), findings=(), complete=False),
        verification=None,
    )


def test_cli_requires_explicit_classification(capsys) -> None:
    code = main(["--old", "old.pdf", "--new", "new.pdf", "--output", "out"])

    captured = capsys.readouterr()
    assert code == 2
    assert "--data-classification" in captured.err


def test_build_runner_uses_selected_provider() -> None:
    assert isinstance(build_runner(HarnessSettings.from_env({})), AntigravityCliRunner)
    assert (
        build_runner(
            HarnessSettings.from_env({"BENEFITS_COMPARE_PROVIDER": "gemini-cli"})
        ).__class__.__name__
        == "GeminiCliRunner"
    )


def test_cli_incomplete_result_uses_exit_code_three(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(
        "benefits_compare.cli.run_comparison",
        lambda *_args: incomplete_result(tmp_path),
    )

    code = main(valid_args(tmp_path))

    captured = capsys.readouterr()
    assert code == 3
    assert "incomplete" in captured.err.lower()
    assert captured.out == ""


def test_cli_rejects_unapproved_model_before_running(tmp_path: Path, monkeypatch, capsys) -> None:
    called = False

    def fail_if_called(*_args):
        nonlocal called
        called = True

    monkeypatch.setattr("benefits_compare.cli.run_comparison", fail_if_called)

    code = main([*valid_args(tmp_path), "--model", "gemini-3.5-pro"])

    captured = capsys.readouterr()
    assert code == 2
    assert "model" in captured.err.lower()
    assert called is False


def test_cli_prints_paths_and_returns_zero_after_complete_write(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    result = incomplete_result(tmp_path).model_copy(
        update={
            "run_status": RunStatus.COMPLETE,
            "stages": (StageRecord(name="report", status=RunStatus.COMPLETE, error_code=None),),
            "metadata": {
                "artifacts_written": True,
                "artifact_paths": {
                    "findings": str(tmp_path / "out" / "findings.json"),
                    "broker_review": str(tmp_path / "out" / "broker-review.md"),
                    "run": str(tmp_path / "out" / "run.json"),
                    "evidence": str(tmp_path / "out" / "evidence"),
                },
            },
        }
    )
    monkeypatch.setattr("benefits_compare.cli.run_comparison", lambda *_args: result)

    code = main(valid_args(tmp_path))

    captured = capsys.readouterr()
    assert code == 0
    assert "findings:" in captured.out
    assert "broker-review:" in captured.out
