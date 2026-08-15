from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest

from benefits_compare.contracts import AssessmentPacket
from benefits_compare.settings import HarnessSettings

FIXTURES = Path(__file__).parent / "fixtures"
POLICY = Path(__file__).parents[1] / "src" / "benefits_compare" / "resources" / "gemini-deny-tools.toml"


@dataclass
class ProcessCall:
    argv: list[str]
    kwargs: dict[str, Any]
    workspace_settings: str | None = None


class FakeProcess:
    def __init__(self, stdout: str, *, cleanup_returncode: int = 0) -> None:
        self.stdout = stdout
        self.cleanup_returncode = cleanup_returncode
        self.calls: list[ProcessCall] = []

    def __call__(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        workspace = kwargs.get("cwd")
        settings_path = Path(workspace) / ".gemini" / "settings.json" if workspace else None
        settings_text = settings_path.read_text() if settings_path and settings_path.exists() else None
        self.calls.append(
            ProcessCall(argv=list(argv), kwargs=kwargs, workspace_settings=settings_text)
        )
        if "--delete-session" in argv:
            return subprocess.CompletedProcess(argv, self.cleanup_returncode, "", "cleanup failed")
        return subprocess.CompletedProcess(argv, 0, self.stdout, "")


class TimeoutProcess(FakeProcess):
    def __call__(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(ProcessCall(argv=list(argv), kwargs=kwargs))
        if "--delete-session" in argv:
            return subprocess.CompletedProcess(argv, 0, "", "")
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])


class PreflightProcess(FakeProcess):
    def __call__(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(ProcessCall(argv=list(argv), kwargs=kwargs))
        if "--version" in argv:
            return subprocess.CompletedProcess(argv, 0, "0.46.0\n", "")
        if "--delete-session" in argv:
            return subprocess.CompletedProcess(argv, 0, "", "")
        return subprocess.CompletedProcess(argv, 0, success_envelope(), "")


class AuthFailureProcess(FakeProcess):
    def __call__(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(ProcessCall(argv=list(argv), kwargs=kwargs))
        if "--delete-session" in argv:
            return subprocess.CompletedProcess(argv, 0, "", "")
        return subprocess.CompletedProcess(argv, 1, "", "authentication required credential=secret")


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


def argv_slice(argv: list[str], flag: str, width: int) -> list[str]:
    index = argv.index(flag)
    return argv[index : index + width]


def test_deny_all_policy_disables_tools_and_mcp() -> None:
    policy = POLICY.read_text()

    assert 'toolName = "*"' in policy
    assert 'mcpName = "*"' in policy
    assert policy.count('decision = "deny"') == 2
    assert "priority = 999" in policy
    assert "priority = 1000" in policy


def test_runner_uses_flash_json_no_extensions_and_policy() -> None:
    fake_process = FakeProcess(success_envelope())

    from benefits_compare.gemini_cli import GeminiCliRunner

    runner = GeminiCliRunner(settings(), run_process=fake_process)
    result = runner.run(packet("p1"))

    assert result.complete is True
    assert result.error_code is None
    assert result.findings == ()
    call = fake_process.calls[0]
    argv = call.argv
    assert argv[:3] == ["gemini", "--model", "gemini-3.5-flash"]
    assert argv_slice(argv, "--output-format", 2) == ["--output-format", "json"]
    assert argv_slice(argv, "--extensions", 2) == ["--extensions", "none"]
    assert "--policy" in argv and "--session-id" in argv and "--skip-trust" in argv
    assert call.kwargs["shell"] is False
    assert call.kwargs["timeout"] == 180
    assert json.loads(call.kwargs["input"])["packet_id"] == "p1"
    workspace_settings = json.loads(call.workspace_settings or "{}")
    assert workspace_settings == {
        "billing": {"overageStrategy": "never"},
        "general": {"plan": {"modelRouting": False}},
        "privacy": {"usageStatisticsEnabled": False},
    }
    workspace = Path(call.kwargs["cwd"])
    assert not workspace.exists()
    assert fake_process.calls[1].argv[:2] == ["gemini", "--delete-session"]


def test_quota_error_is_incomplete_not_empty() -> None:
    fake_process = FakeProcess(error_envelope())

    from benefits_compare.gemini_cli import GeminiCliRunner

    result = GeminiCliRunner(settings(), run_process=fake_process).run(packet("p1"))

    assert result.complete is False
    assert result.findings == ()
    assert result.error_code == "quota_exhausted"


def test_authentication_process_failure_is_stable_without_stderr_leakage() -> None:
    fake_process = AuthFailureProcess("")

    from benefits_compare.gemini_cli import GeminiCliRunner

    result = GeminiCliRunner(settings(), run_process=fake_process).run(packet("p1"))

    assert result.complete is False
    assert result.findings == ()
    assert result.error_code == "authentication_failed"
    assert "credential=secret" not in repr(result)


def test_timeout_is_incomplete_and_attempts_cleanup_once() -> None:
    fake_process = TimeoutProcess("")

    from benefits_compare.gemini_cli import GeminiCliRunner

    result = GeminiCliRunner(settings(), run_process=fake_process).run(packet("p1"))

    assert result.complete is False
    assert result.findings == ()
    assert result.error_code == "packet_timeout"
    assert sum("--delete-session" in call.argv for call in fake_process.calls) == 1


def test_malformed_outer_json_is_incomplete_without_response_leakage() -> None:
    fake_process = FakeProcess("not-json prompt=should-not-appear")

    from benefits_compare.gemini_cli import GeminiCliRunner

    result = GeminiCliRunner(settings(), run_process=fake_process).run(packet("p1"))

    assert result.complete is False
    assert result.findings == ()
    assert result.error_code == "malformed_outer_json"
    assert "should-not-appear" not in repr(result)


def test_malformed_inner_json_is_incomplete() -> None:
    fake_process = FakeProcess(
        json.dumps(
            {
                "session_id": "00000000-0000-4000-8000-000000000003",
                "response": "not-json",
                "stats": {},
            }
        )
    )

    from benefits_compare.gemini_cli import GeminiCliRunner

    result = GeminiCliRunner(settings(), run_process=fake_process).run(packet("p1"))

    assert result.complete is False
    assert result.findings == ()
    assert result.error_code == "malformed_inner_json"


def test_model_mismatch_fails_closed_without_invocation() -> None:
    fake_process = FakeProcess(success_envelope())
    mismatched = replace(settings(), gemini_model="gemini-2.5-pro")

    from benefits_compare.gemini_cli import GeminiCliRunner

    result = GeminiCliRunner(mismatched, run_process=fake_process).run(packet("p1"))

    assert result.complete is False
    assert result.findings == ()
    assert result.error_code == "model_mismatch"
    assert fake_process.calls == []


def test_cleanup_failure_is_incomplete_with_privacy_warning() -> None:
    fake_process = FakeProcess(success_envelope(), cleanup_returncode=1)

    from benefits_compare.gemini_cli import GeminiCliRunner

    result = GeminiCliRunner(settings(), run_process=fake_process).run(packet("p1"))

    assert result.complete is False
    assert result.findings == ()
    assert result.error_code == "session_cleanup_failed"
    assert result.warnings == ("session_cleanup_failed",)
    assert len(fake_process.calls) == 2


def test_preflight_uses_version_and_no_document_probe_without_live_default_call() -> None:
    fake_process = PreflightProcess("")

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
    assert probe.kwargs["shell"] is False
    assert json.loads(probe.kwargs["input"]) == {}


def test_preflight_rejects_prohibited_auth_environment_without_invocation(monkeypatch: pytest.MonkeyPatch) -> None:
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
