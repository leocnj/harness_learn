from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from benefits_compare.antigravity_cli import AntigravityCliRunner
from benefits_compare.contracts import AssessmentPacket
from benefits_compare.settings import HarnessSettings


@dataclass
class ProcessCall:
    argv: list[str]
    kwargs: dict[str, Any]


class ReadyProcess:
    def __init__(self, *, packet_returncode: int = 0, packet_stderr: str = "") -> None:
        self.packet_returncode = packet_returncode
        self.packet_stderr = packet_stderr
        self.calls: list[ProcessCall] = []

    def __call__(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(ProcessCall(list(argv), kwargs))
        if "--version" in argv:
            return subprocess.CompletedProcess(argv, 0, "1.1.4\n", "")
        is_preflight = "preflight" in kwargs.get("args_for_test", "")
        if is_preflight:
            output = {
                "conversation_id": "preflight-conversation",
                "status": "SUCCESS",
                "structured_output": {},
                "usage": {"total_tokens": 3},
            }
            return subprocess.CompletedProcess(argv, 0, json.dumps(output), "")
        output = {
            "conversation_id": "packet-conversation",
            "status": "SUCCESS",
            "structured_output": {"packet_id": "p1", "findings": []},
            "usage": {"total_tokens": 7},
        }
        return subprocess.CompletedProcess(
            argv,
            self.packet_returncode,
            json.dumps(output),
            self.packet_stderr,
        )


class PreflightAwareProcess(ReadyProcess):
    def __call__(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(ProcessCall(list(argv), kwargs))
        if "--version" in argv:
            return subprocess.CompletedProcess(argv, 0, "1.1.4\n", "")
        is_preflight = "Return an empty JSON object" in argv[2]
        if is_preflight:
            output = {
                "conversation_id": "preflight-conversation",
                "status": "SUCCESS",
                "structured_output": {},
                "usage": {"total_tokens": 3},
            }
            return subprocess.CompletedProcess(argv, 0, json.dumps(output), "")
        output = {
            "conversation_id": "packet-conversation",
            "status": "SUCCESS",
            "structured_output": {"packet_id": "p1", "findings": []},
            "usage": {"total_tokens": 7},
        }
        return subprocess.CompletedProcess(
            argv,
            self.packet_returncode,
            json.dumps(output),
            self.packet_stderr,
        )


class TimeoutProcess(PreflightAwareProcess):
    def __call__(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if "--version" in argv:
            return super().__call__(argv, **kwargs)
        self.calls.append(ProcessCall(list(argv), kwargs))
        if "Return an empty JSON object" in argv[2]:
            return super().__call__(argv, **kwargs)
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])


def settings() -> HarnessSettings:
    return HarnessSettings.from_env({})


def packet(packet_id: str = "p1") -> AssessmentPacket:
    return AssessmentPacket(
        packet_id=packet_id,
        top_level_section="medical",
        alignment_ids=("a1",),
        candidates=(),
        evidence=(),
        rubric="classify material changes",
        response_schema={"type": "object"},
    )


def prepared_runner(process: ReadyProcess) -> AntigravityCliRunner:
    runner = AntigravityCliRunner(
        settings(),
        run_process=process,
        which=lambda executable: "/usr/local/bin/agy" if executable == "agy" else None,
    )
    preflight = runner.preflight()
    assert preflight.complete is True
    return runner


def test_runner_uses_headless_schema_bound_plan_mode_without_continuation() -> None:
    process = PreflightAwareProcess()
    result = prepared_runner(process).run(packet())

    assert result.complete is True
    assert result.session_id == "packet-conversation"
    assert result.stats["usage"]["total_tokens"] == 7
    assert len(process.calls) == 3
    call = process.calls[-1]
    argv = call.argv
    assert argv[:3] == ["/usr/local/bin/agy", "--print", argv[2]]
    assert argv[2].startswith("Return only one JSON object")
    assert argv[argv.index("--output-format") : argv.index("--output-format") + 2] == [
        "--output-format",
        "json",
    ]
    assert "--json-schema" in argv
    assert json.loads(argv[argv.index("--json-schema") + 1]) == packet().response_schema
    assert argv[argv.index("--model") : argv.index("--model") + 2] == [
        "--model",
        "Gemini 3.5 Flash (High)",
    ]
    assert argv[argv.index("--mode") : argv.index("--mode") + 2] == ["--mode", "plan"]
    assert "--sandbox" in argv
    assert argv[argv.index("--print-timeout") : argv.index("--print-timeout") + 2] == [
        "--print-timeout",
        "180s",
    ]
    assert not {"--continue", "--conversation", "--dangerously-skip-permissions"}.intersection(argv)
    assert call.kwargs["shell"] is False
    assert "input" not in call.kwargs
    assert not Path(call.kwargs["cwd"]).exists()


def test_preflight_uses_version_and_no_document_probe() -> None:
    process = PreflightAwareProcess()
    runner = AntigravityCliRunner(
        settings(),
        run_process=process,
        which=lambda executable: "/usr/local/bin/agy" if executable == "agy" else None,
    )

    result = runner.preflight()

    assert result.complete is True
    assert result.executable == "/usr/local/bin/agy"
    assert result.version == "1.1.4"
    assert result.model == "gemini-3.5-flash"
    assert len(process.calls) == 2
    assert process.calls[0].argv == ["/usr/local/bin/agy", "--version"]
    probe = process.calls[1]
    assert probe.argv[2].startswith("Return an empty JSON object")
    assert probe.kwargs["shell"] is False
    assert "--json-schema" in probe.argv


def test_authentication_failure_is_stable_without_stderr_leakage() -> None:
    process = PreflightAwareProcess(
        packet_returncode=1, packet_stderr="login required secret=token"
    )
    result = prepared_runner(process).run(packet())

    assert result.complete is False
    assert result.error_code == "authentication_failed"
    assert "secret=token" not in repr(result)


def test_malformed_envelope_is_incomplete_without_response_leakage() -> None:
    class MalformedProcess(PreflightAwareProcess):
        def __call__(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            if "--version" in argv:
                return super().__call__(argv, **kwargs)
            self.calls.append(ProcessCall(list(argv), kwargs))
            if "Return an empty JSON object" in argv[2]:
                return super().__call__(argv, **kwargs)
            return subprocess.CompletedProcess(argv, 0, "not-json secret=prompt", "")

    process = MalformedProcess()
    result = prepared_runner(process).run(packet())

    assert result.complete is False
    assert result.error_code == "agy_malformed_envelope"
    assert "secret=prompt" not in repr(result)


def test_timeout_is_incomplete() -> None:
    process = TimeoutProcess()
    runner = AntigravityCliRunner(
        settings(),
        run_process=process,
        which=lambda executable: "/usr/local/bin/agy" if executable == "agy" else None,
    )
    assert runner.preflight().complete is True

    result = runner.run(packet())

    assert result.complete is False
    assert result.error_code == "packet_timeout"


def test_preflight_rejects_prohibited_auth_environment_without_invocation() -> None:
    process = PreflightAwareProcess()
    runner = AntigravityCliRunner(
        settings(),
        run_process=process,
        which=lambda executable: "/usr/local/bin/agy",
        environ={"GEMINI_API_KEY": "secret"},
    )

    result = runner.preflight()

    assert result.complete is False
    assert result.error_code == "prohibited_auth_env"
    assert process.calls == []


@pytest.mark.parametrize("status", ["ERROR", "CANCELLED"])
def test_non_success_status_is_incomplete(status: str) -> None:
    class StatusProcess(PreflightAwareProcess):
        def __call__(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            if "--version" in argv:
                return super().__call__(argv, **kwargs)
            self.calls.append(ProcessCall(list(argv), kwargs))
            if "Return an empty JSON object" in argv[2]:
                return super().__call__(argv, **kwargs)
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "conversation_id": "packet-conversation",
                        "status": status,
                        "response": "provider rejected request",
                    }
                ),
                "",
            )

    process = StatusProcess()
    result = prepared_runner(process).run(packet())

    assert result.complete is False
    assert result.error_code == "agy_status_error"
