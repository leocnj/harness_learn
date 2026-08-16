from __future__ import annotations

import logging
from pathlib import Path

import pytest

from benefits_compare.cli import build_runner, main
from benefits_compare.contracts import (
    AssessmentBatch,
    ComparisonRequest,
    DataClassification,
    PipelineResult,
    RunStatus,
    StageRecord,
)
from benefits_compare.openrouter import OpenRouterRunner
from benefits_compare.settings import HarnessSettings

MODEL = "vendor/model"


@pytest.fixture(autouse=True)
def openrouter_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("BENEFITS_COMPARE_OPENROUTER_MODEL", MODEL)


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
        model=MODEL,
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


def complete_result(tmp_path: Path) -> PipelineResult:
    return incomplete_result(tmp_path).model_copy(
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


def test_cli_requires_explicit_classification(capsys) -> None:
    code = main(["--old", "old.pdf", "--new", "new.pdf", "--output", "out"])

    captured = capsys.readouterr()
    assert code == 2
    assert "--data-classification" in captured.err


def test_build_runner_constructs_openrouter_runner() -> None:
    runner = build_runner(
        HarnessSettings(openrouter_api_key="test-key", openrouter_model=MODEL)
    )

    assert isinstance(runner, OpenRouterRunner)


def test_cli_model_must_match_openrouter_environment(tmp_path: Path, monkeypatch, capsys) -> None:
    called = False

    def fail_if_called(*_args):
        nonlocal called
        called = True

    monkeypatch.setattr("benefits_compare.cli.run_comparison", fail_if_called)

    code = main([*valid_args(tmp_path), "--model", "other/model"])

    captured = capsys.readouterr()
    assert code == 2
    assert "model" in captured.err.lower()
    assert called is False


def test_cli_loads_dotenv_without_overwriting_explicit_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[bool] = []
    monkeypatch.setattr(
        "benefits_compare.cli.load_dotenv",
        lambda *, override: calls.append(override),
    )
    monkeypatch.setattr("benefits_compare.cli.build_runner", lambda settings: object())
    monkeypatch.setattr(
        "benefits_compare.cli.run_comparison",
        lambda request, runner, settings: complete_result(tmp_path),
    )

    assert main(valid_args(tmp_path)) == 0
    assert calls == [False]


def test_cli_configures_safe_info_logging(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(
        "benefits_compare.cli.logging.basicConfig",
        lambda **kwargs: calls.append(kwargs),
    )
    monkeypatch.setattr("benefits_compare.cli.build_runner", lambda settings: object())
    monkeypatch.setattr(
        "benefits_compare.cli.run_comparison",
        lambda *_args: complete_result(tmp_path),
    )

    assert main(valid_args(tmp_path)) == 0
    assert calls
    assert calls[0]["level"] == logging.INFO
    assert "%(message)s" in str(calls[0]["format"])


def test_cli_incomplete_result_uses_exit_code_three(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setattr("benefits_compare.cli.build_runner", lambda settings: object())
    monkeypatch.setattr(
        "benefits_compare.cli.run_comparison",
        lambda *_args: incomplete_result(tmp_path),
    )

    code = main(valid_args(tmp_path))

    captured = capsys.readouterr()
    assert code == 3
    assert "incomplete" in captured.err.lower()
    assert captured.out == ""


def test_cli_prints_paths_and_returns_zero_after_complete_write(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.setattr("benefits_compare.cli.build_runner", lambda settings: object())
    monkeypatch.setattr(
        "benefits_compare.cli.run_comparison",
        lambda *_args: complete_result(tmp_path),
    )

    code = main(valid_args(tmp_path))

    captured = capsys.readouterr()
    assert code == 0
    assert "findings:" in captured.out
    assert "broker-review:" in captured.out
