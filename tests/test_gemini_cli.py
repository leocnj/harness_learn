from __future__ import annotations

import json
import subprocess
import tomllib
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest

from benefits_compare.contracts import AssessmentPacket
from benefits_compare.settings import HarnessSettings

FIXTURES = Path(__file__).parent / "fixtures"
POLICY = (
    Path(__file__).parents[1] / "src" / "benefits_compare" / "resources" / "gemini-deny-tools.toml"
)


@dataclass
class ProcessCall:
    argv: list[str]
    kwargs: dict[str, Any]
    workspace_settings: str | None = None
    environment: dict[str, str] | None = None


def record_call(calls: list[ProcessCall], argv: list[str], kwargs: dict[str, Any]) -> None:
    workspace = kwargs.get("cwd")
    settings_path = Path(workspace) / ".gemini" / "settings.json" if workspace else None
    settings_text = settings_path.read_text() if settings_path and settings_path.exists() else None
    environment = dict(kwargs["env"]) if kwargs.get("env") is not None else None
    calls.append(
        ProcessCall(
            argv=list(argv),
            kwargs=kwargs,
            workspace_settings=settings_text,
            environment=environment,
        )
    )


def response_for_request(raw: str, argv: list[str], *, session_id: str | None = None) -> str:
    try:
        envelope = json.loads(raw)
    except json.JSONDecodeError:
        return raw
    if not isinstance(envelope, dict) or "--session-id" not in argv:
        return raw
    request_session_id = session_id or argv[argv.index("--session-id") + 1]
    envelope["session_id"] = request_session_id
    return json.dumps(envelope)


class FakeProcess:
    def __init__(self, stdout: str, *, cleanup_returncode: int = 0) -> None:
        self.stdout = stdout
        self.cleanup_returncode = cleanup_returncode
        self.calls: list[ProcessCall] = []

    def __call__(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        record_call(self.calls, argv, kwargs)
        if "--delete-session" in argv:
            return subprocess.CompletedProcess(argv, self.cleanup_returncode, "", "cleanup failed")
        return subprocess.CompletedProcess(argv, 0, self.stdout, "")


class ReadyProcess:
    def __init__(
        self,
        packet_stdout: str,
        *,
        packet_returncode: int = 0,
        packet_stderr: str = "",
        cleanup_returncodes: tuple[int, ...] = (0,),
        packet_session_id: str | None = None,
    ) -> None:
        self.packet_stdout = packet_stdout
        self.packet_returncode = packet_returncode
        self.packet_stderr = packet_stderr
        self.cleanup_returncodes = cleanup_returncodes
        self.packet_session_id = packet_session_id
        self.cleanup_count = 0
        self.calls: list[ProcessCall] = []

    def __call__(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        record_call(self.calls, argv, kwargs)
        if "--version" in argv:
            return subprocess.CompletedProcess(argv, 0, "0.46.0\n", "")
        if "--delete-session" in argv:
            returncode = self.cleanup_returncodes[
                min(self.cleanup_count, len(self.cleanup_returncodes) - 1)
            ]
            self.cleanup_count += 1
            return subprocess.CompletedProcess(argv, returncode, "", "cleanup failed")
        response = self.packet_stdout if kwargs.get("input") != "{}" else success_envelope()
        session_override = self.packet_session_id if kwargs.get("input") != "{}" else None
        returncode = 0 if kwargs.get("input") == "{}" else self.packet_returncode
        stderr = "" if kwargs.get("input") == "{}" else self.packet_stderr
        return subprocess.CompletedProcess(
            argv,
            returncode,
            response_for_request(response, argv, session_id=session_override),
            stderr,
        )


class TimeoutProcess(ReadyProcess):
    def __call__(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        record_call(self.calls, argv, kwargs)
        if "--version" in argv:
            return subprocess.CompletedProcess(argv, 0, "0.46.0\n", "")
        if "--delete-session" in argv:
            return subprocess.CompletedProcess(argv, 0, "", "")
        if kwargs.get("input") == "{}":
            return subprocess.CompletedProcess(
                argv, 0, response_for_request(success_envelope(), argv), ""
            )
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])


class PreflightProcess(ReadyProcess):
    def __init__(self) -> None:
        super().__init__(success_envelope())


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


def success_envelope() -> str:
    return (FIXTURES / "gemini_success.json").read_text()


def error_envelope() -> str:
    return (FIXTURES / "gemini_error.json").read_text()


def mixed_models_envelope() -> str:
    return (FIXTURES / "gemini_mixed_models.json").read_text()


def argv_slice(argv: list[str], flag: str, width: int) -> list[str]:
    index = argv.index(flag)
    return argv[index : index + width]


def prepared_runner(process: ReadyProcess, environ: dict[str, str] | None = None):
    from benefits_compare.gemini_cli import GeminiCliRunner

    runner = GeminiCliRunner(
        settings(),
        run_process=process,
        which=lambda executable: "/usr/local/bin/gemini",
        environ=environ,
    )
    preflight = runner.preflight()
    assert preflight.complete is True
    return runner


def packet_call(process: ReadyProcess) -> ProcessCall:
    return next(call for call in process.calls if call.kwargs.get("input") not in {None, "{}"})


def test_deny_all_policy_disables_tools_and_mcp() -> None:
    policy = POLICY.read_text()
    parsed = tomllib.loads(policy)

    assert parsed == {
        "rule": [
            {
                "toolName": "*",
                "decision": "deny",
                "priority": 999,
                "denyMessage": "Benefits comparison assessment is data-only; tools are disabled.",
            },
            {
                "toolName": "*",
                "mcpName": "*",
                "decision": "deny",
                "priority": 1000,
                "denyMessage": "MCP tools are disabled for benefits comparison assessment.",
            },
        ]
    }


def test_runner_uses_flash_json_no_extensions_and_policy() -> None:
    fake_process = ReadyProcess(success_envelope())
    runner = prepared_runner(fake_process)
    result = runner.run(packet("p1"))

    assert result.complete is True
    assert result.error_code is None
    assert result.findings == ()
    call = packet_call(fake_process)
    argv = call.argv
    assert argv[:3] == ["/usr/local/bin/gemini", "--model", "gemini-3.5-flash"]
    assert argv_slice(argv, "--output-format", 2) == ["--output-format", "json"]
    assert argv_slice(argv, "--approval-mode", 2) == ["--approval-mode", "plan"]
    assert argv_slice(argv, "--extensions", 2) == ["--extensions", "none"]
    assert "--policy" in argv and "--session-id" in argv and "--skip-trust" in argv
    assert argv_slice(argv, "--policy", 2) == ["--policy", str(POLICY)]
    assert call.kwargs["shell"] is False
    assert call.kwargs["timeout"] == 180
    assert json.loads(call.kwargs["input"])["packet_id"] == "p1"
    workspace_settings = json.loads(call.workspace_settings or "{}")
    assert workspace_settings == {
        "billing": {"overageStrategy": "never"},
        "general": {"plan": {"modelRouting": False}},
        "privacy": {"usageStatisticsEnabled": False},
        "security": {"auth": {"useExternal": True}},
    }
    workspace = Path(call.kwargs["cwd"])
    assert not workspace.exists()
    request_session_id = argv[argv.index("--session-id") + 1]
    assert result.session_id == request_session_id
    assert fake_process.calls[-1].argv == [
        "/usr/local/bin/gemini",
        "--delete-session",
        request_session_id,
    ]


def test_quota_error_is_incomplete_not_empty() -> None:
    fake_process = ReadyProcess(error_envelope())
    result = prepared_runner(fake_process).run(packet("p1"))

    assert result.complete is False
    assert result.findings == ()
    assert result.error_code == "quota_exhausted"


def test_authentication_process_failure_is_stable_without_stderr_leakage() -> None:
    fake_process = ReadyProcess(
        "", packet_returncode=1, packet_stderr="authentication required credential=secret"
    )
    result = prepared_runner(fake_process).run(packet("p1"))

    assert result.complete is False
    assert result.findings == ()
    assert result.error_code == "authentication_failed"
    assert "credential=secret" not in repr(result)


def test_timeout_is_incomplete_and_attempts_cleanup_once() -> None:
    fake_process = TimeoutProcess("")
    result = prepared_runner(fake_process).run(packet("p1"))

    assert result.complete is False
    assert result.findings == ()
    assert result.error_code == "packet_timeout"
    assert sum("--delete-session" in call.argv for call in fake_process.calls) == 2


def test_malformed_outer_json_is_incomplete_without_response_leakage() -> None:
    fake_process = ReadyProcess("not-json prompt=should-not-appear")
    result = prepared_runner(fake_process).run(packet("p1"))

    assert result.complete is False
    assert result.findings == ()
    assert result.error_code == "malformed_outer_json"
    assert "should-not-appear" not in repr(result)


def test_malformed_inner_json_is_incomplete() -> None:
    fake_process = ReadyProcess(
        json.dumps(
            {
                "session_id": "00000000-0000-4000-8000-000000000003",
                "response": "not-json",
                "stats": {},
            }
        )
    )

    result = prepared_runner(fake_process).run(packet("p1"))

    assert result.complete is False
    assert result.findings == ()
    assert result.error_code == "malformed_inner_json"


def test_malformed_inner_schema_preserves_repair_diagnostics() -> None:
    invalid_response = json.dumps(
        {
            "packet_id": "p1",
            "findings": [{"finding_id": "missing-required-fields"}],
        }
    )
    fake_process = ReadyProcess(
        json.dumps(
            {
                "session_id": "00000000-0000-4000-8000-000000000005",
                "response": invalid_response,
                "stats": {"models": {}},
            }
        )
    )

    result = prepared_runner(fake_process).run(packet("p1"))

    assert result.complete is False
    assert result.error_code == "malformed_inner_schema"
    assert result.stats["raw_response"] == invalid_response
    assert result.stats["validation_errors"]
    assert "materiality" in repr(result.stats["validation_errors"])


def test_model_mismatch_fails_closed_without_invocation() -> None:
    fake_process = ReadyProcess(success_envelope())
    mismatched = replace(settings(), gemini_model="gemini-2.5-pro")

    from benefits_compare.gemini_cli import GeminiCliRunner

    runner = GeminiCliRunner(mismatched, run_process=fake_process)
    preflight = runner.preflight()
    result = runner.run(packet("p1"))

    assert preflight.complete is False
    assert preflight.error_code == "model_mismatch"
    assert result.complete is False
    assert result.findings == ()
    assert result.error_code == "preflight_required"
    assert fake_process.calls == []


def test_cleanup_failure_is_incomplete_with_privacy_warning() -> None:
    fake_process = ReadyProcess(success_envelope(), cleanup_returncodes=(0, 1))
    result = prepared_runner(fake_process).run(packet("p1"))

    assert result.complete is False
    assert result.findings == ()
    assert result.error_code == "session_cleanup_failed"
    assert result.warnings == ("session_cleanup_failed",)
    assert len(fake_process.calls) == 5


def test_preflight_uses_version_and_no_document_probe_without_live_default_call() -> None:
    fake_process = PreflightProcess()

    from benefits_compare.gemini_cli import GeminiCliRunner

    runner = GeminiCliRunner(
        settings(),
        run_process=fake_process,
        which=lambda executable: "/usr/local/bin/gemini" if executable == "gemini" else None,
    )
    result = runner.preflight()

    assert result.complete is True
    assert result.executable == "/usr/local/bin/gemini"
    assert result.version == "0.46.0"
    assert result.model == "gemini-3.5-flash"
    assert len(fake_process.calls) == 3
    assert fake_process.calls[0].argv == ["/usr/local/bin/gemini", "--version"]
    probe = fake_process.calls[1]
    assert probe.argv[:3] == ["/usr/local/bin/gemini", "--model", "gemini-3.5-flash"]
    assert argv_slice(probe.argv, "--output-format", 2) == ["--output-format", "json"]
    assert argv_slice(probe.argv, "--extensions", 2) == ["--extensions", "none"]
    assert argv_slice(probe.argv, "--approval-mode", 2) == ["--approval-mode", "plan"]
    assert probe.kwargs["shell"] is False
    assert json.loads(probe.kwargs["input"]) == {}
    assert fake_process.calls[-1].argv == [
        "/usr/local/bin/gemini",
        "--delete-session",
        probe.argv[probe.argv.index("--session-id") + 1],
    ]


def test_preflight_rejects_prohibited_auth_environment_without_invocation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_process = FakeProcess("")
    monkeypatch.setenv("GEMINI_API_KEY", "secret-that-must-not-leak")

    from benefits_compare.gemini_cli import GeminiCliRunner

    result = GeminiCliRunner(
        settings(),
        run_process=fake_process,
        which=lambda executable: "/usr/local/bin/gemini",
    ).preflight()

    assert result.complete is False
    assert result.error_code == "prohibited_auth_env"
    assert "secret-that-must-not-leak" not in repr(result)
    assert fake_process.calls == []


def test_run_requires_successful_preflight() -> None:
    fake_process = ReadyProcess(success_envelope())

    from benefits_compare.gemini_cli import GeminiCliRunner

    result = GeminiCliRunner(
        settings(),
        run_process=fake_process,
        which=lambda executable: "/usr/local/bin/gemini",
    ).run(packet("p1"))

    assert result.complete is False
    assert result.error_code == "preflight_required"
    assert fake_process.calls == []


def test_preflight_failure_keeps_run_guarded() -> None:
    fake_process = ReadyProcess(success_envelope())

    from benefits_compare.gemini_cli import GeminiCliRunner

    runner = GeminiCliRunner(
        settings(),
        run_process=fake_process,
        which=lambda executable: None,
    )
    preflight = runner.preflight()
    result = runner.run(packet("p1"))

    assert preflight.complete is False
    assert preflight.error_code == "executable_not_found"
    assert result.complete is False
    assert result.error_code == "preflight_required"
    assert fake_process.calls == []


def test_session_id_mismatch_is_incomplete_and_cleanup_uses_request_id() -> None:
    fake_process = ReadyProcess(
        success_envelope(),
        packet_session_id="00000000-0000-4000-8000-000000000099",
    )
    runner = prepared_runner(fake_process)

    result = runner.run(packet("p1"))
    call = packet_call(fake_process)
    request_session_id = call.argv[call.argv.index("--session-id") + 1]

    assert result.complete is False
    assert result.error_code == "session_id_mismatch"
    assert result.findings == ()
    assert result.session_id == request_session_id
    assert fake_process.calls[-1].argv == [
        "/usr/local/bin/gemini",
        "--delete-session",
        request_session_id,
    ]


def test_mixed_declared_models_fail_closed() -> None:
    fake_process = ReadyProcess(mixed_models_envelope())
    runner = prepared_runner(fake_process)

    result = runner.run(packet("p1"))

    assert result.complete is False
    assert result.error_code == "model_mismatch"
    assert result.findings == ()


def test_returned_flash_model_metadata_is_preserved() -> None:
    envelope = json.loads(success_envelope())
    envelope["stats"] = {"models": {"gemini-3.5-flash": {"requests": 1}}}
    fake_process = ReadyProcess(json.dumps(envelope))

    result = prepared_runner(fake_process).run(packet("p1"))

    assert result.complete is True
    assert result.stats["models"] == {"gemini-3.5-flash": {"requests": 1}}


def test_subprocess_environment_removes_provider_variables_and_disables_telemetry() -> None:
    environ = {
        "PATH": "/usr/bin",
        "SAFE_VALUE": "retained",
        "GOOGLE_GENAI_USE_VERTEXAI": "true",
        "GOOGLE_VERTEX_AI_PROJECT": "secret-project",
        "GEMINI_TELEMETRY_ENABLED": "true",
        "GEMINI_TELEMETRY_TRACES_ENABLED": "true",
    }
    fake_process = ReadyProcess(success_envelope())
    runner = prepared_runner(fake_process, environ=environ)

    runner.run(packet("p1"))

    for call in fake_process.calls:
        assert call.environment is not None
        assert "GOOGLE_GENAI_USE_VERTEXAI" not in call.environment
        assert "GOOGLE_VERTEX_AI_PROJECT" not in call.environment
        assert call.environment["GEMINI_TELEMETRY_ENABLED"] == "false"
        assert call.environment["GEMINI_TELEMETRY_TRACES_ENABLED"] == "false"
        assert call.environment["SAFE_VALUE"] == "retained"


@pytest.mark.live_gemini
def test_live_gemini_preflight_probe_is_no_document() -> None:
    from benefits_compare.gemini_cli import GeminiCliRunner

    result = GeminiCliRunner(HarnessSettings.from_env()).preflight()

    assert result.complete is True, result.error_code
