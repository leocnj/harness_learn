from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from benefits_compare.contracts import (
    ComparisonRequest,
    DataClassification,
    PipelineResult,
    RunStatus,
)
from benefits_compare.pipeline import run_comparison
from benefits_compare.settings import ConfigurationError, HarnessSettings


def build_runner(settings: HarnessSettings) -> Any:
    from benefits_compare.openrouter import OpenRouterRunner

    return OpenRouterRunner(settings)


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    try:
        arguments = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code)

    load_dotenv(override=False)
    try:
        settings = HarnessSettings.from_env()
    except ConfigurationError as exc:
        print(f"error: OpenRouter configuration rejected: {exc}", file=sys.stderr)
        return 2

    model = settings.openrouter_model if arguments.model is None else arguments.model
    if model != settings.openrouter_model:
        print(
            "error: --model must exactly match BENEFITS_COMPARE_OPENROUTER_MODEL",
            file=sys.stderr,
        )
        return 2

    request = ComparisonRequest(
        old=str(Path(arguments.old).expanduser()),
        new=str(Path(arguments.new).expanduser()),
        output=str(Path(arguments.output).expanduser()),
        classification=DataClassification(arguments.data_classification),
        model=model,
    )
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    runner = build_runner(settings)
    try:
        result = run_comparison(request, runner, settings)
    except (OSError, RuntimeError, TypeError, ValueError):
        print("error: comparison failed before artifacts could be written", file=sys.stderr)
        return 3

    if result.run_status is RunStatus.INCOMPLETE:
        if _preflight_rejected(result):
            print("error: comparison rejected during preflight", file=sys.stderr)
            return 2
        print("error: comparison is incomplete; review the run metadata", file=sys.stderr)
        return 3

    if not _artifacts_written(result):
        print("error: comparison completed without confirmed artifacts", file=sys.stderr)
        return 3
    _print_artifact_paths(result)
    if result.run_status is RunStatus.COMPLETE_WITH_WARNINGS:
        return 1
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="benefits-compare",
        description="Compare two benefits booklets with bounded, evidence-first assessment.",
        allow_abbrev=False,
    )
    parser.add_argument("--old", required=True, help="path to the old booklet PDF")
    parser.add_argument("--new", required=True, help="path to the new booklet PDF")
    parser.add_argument("--output", required=True, help="directory for comparison artifacts")
    parser.add_argument(
        "--data-classification",
        required=True,
        choices=tuple(classification.value for classification in DataClassification),
        help="explicitly approved input classification",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="OpenRouter model; if supplied, must match BENEFITS_COMPARE_OPENROUTER_MODEL",
    )
    return parser


def _preflight_rejected(result: PipelineResult) -> bool:
    return bool(
        result.stages
        and result.stages[0].name == "preflight"
        and result.stages[0].status is RunStatus.INCOMPLETE
    )


def _artifacts_written(result: PipelineResult) -> bool:
    if result.metadata.get("artifacts_written") is not True:
        return False
    paths = result.metadata.get("artifact_paths")
    if not isinstance(paths, Mapping):
        return False
    return all(
        isinstance(paths.get(key), str) and paths[key]
        for key in ("findings", "broker_review", "run", "evidence")
    )


def _print_artifact_paths(result: PipelineResult) -> None:
    paths = result.metadata["artifact_paths"]
    assert isinstance(paths, Mapping)
    print(f"findings: {paths['findings']}")
    print(f"broker-review: {paths['broker_review']}")
    print(f"run: {paths['run']}")
    print(f"evidence: {paths['evidence']}")
