from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from packaging.version import InvalidVersion, Version
from pydantic import ValidationError

from benefits_compare.contracts import (
    AssessedFinding,
    AssessmentPacket,
    GeminiPreflight,
    PacketResult,
)
from benefits_compare.settings import (
    PINNED_GEMINI_MODEL,
    PROHIBITED_AUTH_VARS,
    HarnessSettings,
)

ProcessRunner = Callable[..., subprocess.CompletedProcess[str]]
ExecutableResolver = Callable[[str], str | None]

PACKET_PROMPT = "Return only assessment JSON for the request supplied on stdin."
PREFLIGHT_PROMPT = "Return only an empty JSON object."
SETTINGS_JSON = """{
  "billing": {"overageStrategy": "never"},
  "general": {"plan": {"modelRouting": false}},
  "privacy": {"usageStatisticsEnabled": false}
}
"""
POLICY_PATH = Path(__file__).with_name("resources") / "gemini-deny-tools.toml"
VERSION_TIMEOUT_SECONDS = 30
CLEANUP_TIMEOUT_SECONDS = 30
VERSION_PATTERN = re.compile(r"\b\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?\b")
PROVIDER_ENV_VARS = (
    "GOOGLE_GENAI_USE_VERTEXAI",
    "GOOGLE_VERTEX_AI_PROJECT",
    "GOOGLE_VERTEX_AI_LOCATION",
    "GOOGLE_VERTEX_BASE_URL",
    "GCLOUD_PROJECT",
    "GOOGLE_CLOUD_QUOTA_PROJECT",
    "OTLP_GOOGLE_CLOUD_PROJECT",
)
TELEMETRY_ENV_VARS = (
    "GEMINI_TELEMETRY_ENABLED",
    "GEMINI_TELEMETRY_TRACES_ENABLED",
    "GEMINI_TELEMETRY_TARGET",
    "GEMINI_TELEMETRY_OTLP_ENDPOINT",
    "GEMINI_TELEMETRY_OTLP_PROTOCOL",
    "GEMINI_TELEMETRY_OUTFILE",
    "GEMINI_TELEMETRY_LOG_PROMPTS",
    "GEMINI_TELEMETRY_USE_COLLECTOR",
    "GEMINI_TELEMETRY_USE_CLI_AUTH",
)
SANITIZED_ENV_VARS = frozenset((*PROHIBITED_AUTH_VARS, *PROVIDER_ENV_VARS, *TELEMETRY_ENV_VARS))


class GeminiCliRunner:
    """Run one bounded, data-only Gemini CLI assessment packet.

    Retry and schema-repair policy belongs to the assessment orchestrator. This
    runner intentionally performs one packet invocation and one cleanup attempt.
    """

    def __init__(
        self,
        settings: HarnessSettings,
        *,
        run_process: ProcessRunner | None = None,
        which: ExecutableResolver | None = None,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        self.settings = settings
        self._run_process = subprocess.run if run_process is None else run_process
        self._which = shutil.which if which is None else which
        self._environ = os.environ if environ is None else environ
        self._resolved_executable: str | None = None

    def preflight(self) -> GeminiPreflight:
        self._resolved_executable = None
        blocked = _blocked_auth_vars(self._environ)
        if blocked:
            return _preflight_failure("prohibited_auth_env")
        if self.settings.gemini_model != PINNED_GEMINI_MODEL:
            return _preflight_failure("model_mismatch", model=self.settings.gemini_model)
        if not POLICY_PATH.is_file():
            return _preflight_failure("policy_missing", model=self.settings.gemini_model)

        executable = self._which(self.settings.gemini_executable)
        if executable is None:
            return _preflight_failure("executable_not_found")

        try:
            version_result = self._run_process(
                [executable, "--version"],
                shell=False,
                timeout=VERSION_TIMEOUT_SECONDS,
                capture_output=True,
                text=True,
                env=_sanitized_environment(self._environ),
            )
        except subprocess.TimeoutExpired:
            return _preflight_failure("preflight_timeout", executable=executable)
        except OSError:
            return _preflight_failure("preflight_execution_failed", executable=executable)

        if version_result.returncode != 0:
            return _preflight_failure(
                _process_failure_code(version_result.stdout, version_result.stderr),
                executable=executable,
            )
        version = _parse_version(version_result.stdout)
        if version is None:
            return _preflight_failure("invalid_cli_version", executable=executable)
        try:
            parsed_version = Version(version)
        except InvalidVersion:
            return _preflight_failure("invalid_cli_version", executable=executable, version=version)
        if parsed_version < self.settings.minimum_gemini_version:
            return _preflight_failure(
                "unsupported_cli_version", executable=executable, version=version
            )

        session_id = str(uuid.uuid4())
        warnings: tuple[str, ...] = ()
        result: GeminiPreflight
        with tempfile.TemporaryDirectory(prefix="benefits-compare-preflight-") as temp_dir:
            workspace = Path(temp_dir)
            try:
                _write_workspace_settings(workspace)
                probe_argv = _build_argv(
                    executable=executable,
                    model=self.settings.gemini_model,
                    prompt=PREFLIGHT_PROMPT,
                    policy_path=POLICY_PATH,
                    session_id=session_id,
                )
                probe = self._run_process(
                    probe_argv,
                    input="{}",
                    text=True,
                    shell=False,
                    cwd=workspace,
                    timeout=self.settings.packet_timeout_seconds,
                    capture_output=True,
                    env=_sanitized_environment(self._environ),
                )
                result, warnings = self._preflight_probe_result(
                    probe,
                    executable=executable,
                    version=version,
                    session_id=session_id,
                )
            except subprocess.TimeoutExpired:
                result = _preflight_failure(
                    "preflight_probe_timeout", executable=executable, version=version
                )
            except OSError:
                result = _preflight_failure(
                    "preflight_execution_failed", executable=executable, version=version
                )
            finally:
                cleanup_failed = self._cleanup(executable, session_id, workspace)
                if cleanup_failed:
                    warnings = _add_warning(warnings, "session_cleanup_failed")

            if cleanup_failed:
                result = result.model_copy(
                    update={
                        "complete": False,
                        "error_code": "session_cleanup_failed",
                        "warnings": warnings,
                    }
                )
            elif warnings:
                result = result.model_copy(update={"warnings": warnings})

        if result.complete:
            self._resolved_executable = executable
        return result

    def run(self, packet: AssessmentPacket) -> PacketResult:
        if self._resolved_executable is None:
            return _packet_failure(packet.packet_id, "preflight_required")
        if self._blocked_authentication():
            return _packet_failure(packet.packet_id, "prohibited_auth_env")
        if self.settings.gemini_model != PINNED_GEMINI_MODEL:
            return _packet_failure(packet.packet_id, "model_mismatch")
        if not POLICY_PATH.is_file():
            return _packet_failure(packet.packet_id, "policy_missing")

        executable = self._resolved_executable
        session_id = str(uuid.uuid4())
        result: PacketResult
        warnings: tuple[str, ...] = ()
        with tempfile.TemporaryDirectory(prefix="benefits-compare-packet-") as temp_dir:
            workspace = Path(temp_dir)
            try:
                _write_workspace_settings(workspace)
                argv = _build_argv(
                    executable=executable,
                    model=self.settings.gemini_model,
                    prompt=PACKET_PROMPT,
                    policy_path=POLICY_PATH,
                    session_id=session_id,
                )
                completed = self._run_process(
                    argv,
                    input=packet.model_dump_json(),
                    text=True,
                    shell=False,
                    cwd=workspace,
                    timeout=self.settings.packet_timeout_seconds,
                    capture_output=True,
                    env=_sanitized_environment(self._environ),
                )
                result = _packet_result_from_process(completed, packet, session_id)
                warnings = result.warnings
            except subprocess.TimeoutExpired:
                result = _packet_failure(packet.packet_id, "packet_timeout", session_id=session_id)
            except OSError:
                result = _packet_failure(
                    packet.packet_id, "packet_execution_failed", session_id=session_id
                )
            finally:
                cleanup_failed = self._cleanup(
                    executable,
                    session_id,
                    workspace,
                )
                if cleanup_failed:
                    warnings = _add_warning(warnings, "session_cleanup_failed")

            if cleanup_failed:
                result = result.model_copy(
                    update={
                        "complete": False,
                        "findings": (),
                        "error_code": result.error_code or "session_cleanup_failed",
                        "warnings": warnings,
                    }
                )
            elif warnings != result.warnings:
                result = result.model_copy(update={"warnings": warnings})

        return result

    def _blocked_authentication(self) -> bool:
        return bool(_blocked_auth_vars(self._environ))

    def _cleanup(self, executable: str, session_id: str, workspace: Path) -> bool:
        try:
            completed = self._run_process(
                [executable, "--delete-session", session_id],
                cwd=workspace,
                shell=False,
                timeout=CLEANUP_TIMEOUT_SECONDS,
                capture_output=True,
                text=True,
                env=_sanitized_environment(self._environ),
            )
        except (OSError, subprocess.TimeoutExpired):
            return True
        return completed.returncode != 0

    def _preflight_probe_result(
        self,
        completed: subprocess.CompletedProcess[str],
        *,
        executable: str,
        version: str,
        session_id: str,
    ) -> tuple[GeminiPreflight, tuple[str, ...]]:
        outer, error_code = _parse_outer(completed.stdout)
        if error_code is not None:
            if completed.returncode != 0:
                return (
                    _preflight_failure(
                        _process_failure_code(completed.stdout, completed.stderr),
                        executable=executable,
                        version=version,
                        model=self.settings.gemini_model,
                    ),
                    (),
                )
            return (
                _preflight_failure(
                    error_code,
                    executable=executable,
                    version=version,
                    model=self.settings.gemini_model,
                ),
                (),
            )
        assert outer is not None
        if outer["session_id"] != session_id:
            return (
                _preflight_failure(
                    "session_id_mismatch",
                    executable=executable,
                    version=version,
                    model=self.settings.gemini_model,
                ),
                _outer_warnings(outer),
            )
        if completed.returncode != 0:
            return (
                _preflight_failure(
                    _process_failure_code(completed.stdout, completed.stderr),
                    executable=executable,
                    version=version,
                    model=self.settings.gemini_model,
                ),
                _outer_warnings(outer),
            )
        if _envelope_model_mismatch(outer, self.settings.gemini_model):
            return (
                _preflight_failure(
                    "model_mismatch",
                    executable=executable,
                    version=version,
                    model=self.settings.gemini_model,
                ),
                _outer_warnings(outer),
            )
        if "error" in outer and outer["error"] is not None:
            return (
                _preflight_failure(
                    _gemini_error_code(outer["error"]),
                    executable=executable,
                    version=version,
                    model=self.settings.gemini_model,
                ),
                _outer_warnings(outer),
            )
        if not isinstance(outer.get("response"), str):
            return (
                _preflight_failure(
                    "malformed_outer_envelope",
                    executable=executable,
                    version=version,
                    model=self.settings.gemini_model,
                ),
                _outer_warnings(outer),
            )
        try:
            inner = json.loads(outer["response"])
        except (TypeError, json.JSONDecodeError):
            return (
                _preflight_failure(
                    "malformed_inner_json",
                    executable=executable,
                    version=version,
                    model=self.settings.gemini_model,
                ),
                _outer_warnings(outer),
            )
        if not isinstance(inner, dict):
            return (
                _preflight_failure(
                    "malformed_inner_json",
                    executable=executable,
                    version=version,
                    model=self.settings.gemini_model,
                ),
                _outer_warnings(outer),
            )
        return (
            GeminiPreflight(
                complete=True,
                executable=executable,
                version=version,
                model=self.settings.gemini_model,
                error_code=None,
                warnings=(),
            ),
            _outer_warnings(outer),
        )


def _build_argv(
    *,
    executable: str,
    model: str,
    prompt: str,
    policy_path: Path,
    session_id: str,
) -> list[str]:
    return [
        executable,
        "--model",
        model,
        "--prompt",
        prompt,
        "--output-format",
        "json",
        "--approval-mode",
        "plan",
        "--extensions",
        "none",
        "--policy",
        str(policy_path),
        "--session-id",
        session_id,
        "--skip-trust",
    ]


def _write_workspace_settings(workspace: Path) -> None:
    settings_path = workspace / ".gemini" / "settings.json"
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(SETTINGS_JSON)


def _blocked_auth_vars(environ: Mapping[str, str]) -> tuple[str, ...]:
    return tuple(name for name in PROHIBITED_AUTH_VARS if environ.get(name))


def _parse_version(stdout: str | None) -> str | None:
    match = VERSION_PATTERN.search(stdout or "")
    return match.group(0) if match else None


def _parse_outer(stdout: str | None) -> tuple[dict[str, Any] | None, str | None]:
    try:
        parsed = json.loads(stdout or "")
    except (TypeError, json.JSONDecodeError):
        return None, "malformed_outer_json"
    if not isinstance(parsed, dict):
        return None, "malformed_outer_envelope"
    if not isinstance(parsed.get("session_id"), str) or not parsed["session_id"]:
        return None, "malformed_outer_envelope"
    stats = parsed.get("stats", {})
    if not isinstance(stats, dict):
        return None, "malformed_outer_envelope"
    if "models" in stats and not isinstance(stats["models"], dict):
        return None, "malformed_outer_envelope"
    if "error" not in parsed and not isinstance(parsed.get("response"), str):
        return None, "malformed_outer_envelope"
    return parsed, None


def _packet_result_from_process(
    completed: subprocess.CompletedProcess[str],
    packet: AssessmentPacket,
    generated_session_id: str,
) -> PacketResult:
    outer, error_code = _parse_outer(completed.stdout)
    if error_code is not None:
        if completed.returncode != 0:
            return _packet_failure(
                packet.packet_id,
                _process_failure_code(completed.stdout, completed.stderr),
                session_id=generated_session_id,
            )
        return _packet_failure(packet.packet_id, error_code, session_id=generated_session_id)
    assert outer is not None

    if outer["session_id"] != generated_session_id:
        return _packet_failure(
            packet.packet_id,
            "session_id_mismatch",
            session_id=generated_session_id,
        )

    session_id = outer["session_id"]
    warnings = _outer_warnings(outer)
    if completed.returncode != 0:
        return _packet_failure(
            packet.packet_id,
            _process_failure_code(completed.stdout, completed.stderr),
            warnings=warnings,
            session_id=session_id,
        )
    if _envelope_model_mismatch(outer, PINNED_GEMINI_MODEL):
        return _packet_failure(
            packet.packet_id,
            "model_mismatch",
            warnings=warnings,
            session_id=session_id,
        )
    if "error" in outer and outer["error"] is not None:
        return _packet_failure(
            packet.packet_id,
            _gemini_error_code(outer["error"]),
            warnings=warnings,
            session_id=session_id,
        )
    response = outer.get("response")
    if not isinstance(response, str):
        return _packet_failure(
            packet.packet_id,
            "malformed_outer_envelope",
            warnings=warnings,
            session_id=session_id,
        )
    try:
        inner = json.loads(response)
    except (TypeError, json.JSONDecodeError):
        return _packet_failure(
            packet.packet_id,
            "malformed_inner_json",
            warnings=warnings,
            session_id=session_id,
        )
    if not isinstance(inner, dict):
        return _packet_failure(
            packet.packet_id,
            "malformed_inner_json",
            warnings=warnings,
            session_id=session_id,
        )
    if inner.get("packet_id") != packet.packet_id:
        return _packet_failure(
            packet.packet_id,
            "packet_id_mismatch",
            warnings=warnings,
            session_id=session_id,
        )
    raw_findings = inner.get("findings")
    if not isinstance(raw_findings, list):
        return _packet_failure(
            packet.packet_id,
            "malformed_inner_schema",
            warnings=warnings,
            session_id=session_id,
            stats=_schema_failure_stats(
                outer,
                response,
                [{"loc": ["findings"], "msg": "Expected a JSON array.", "type": "list_type"}],
            ),
        )
    try:
        findings = tuple(AssessedFinding.model_validate(item) for item in raw_findings)
    except ValidationError as exc:
        return _packet_failure(
            packet.packet_id,
            "malformed_inner_schema",
            warnings=warnings,
            session_id=session_id,
            stats=_schema_failure_stats(outer, response, _normalized_validation_errors(exc)),
        )
    except (TypeError, ValueError) as exc:
        return _packet_failure(
            packet.packet_id,
            "malformed_inner_schema",
            warnings=warnings,
            session_id=session_id,
            stats=_schema_failure_stats(
                outer,
                response,
                [
                    {
                        "loc": ["findings"],
                        "msg": str(exc) or "Invalid finding.",
                        "type": "value_error",
                    }
                ],
            ),
        )
    stats = outer.get("stats", {})
    return PacketResult(
        packet_id=packet.packet_id,
        complete=True,
        findings=findings,
        error_code=None,
        warnings=warnings,
        session_id=session_id,
        stats=stats,
    )


def _packet_failure(
    packet_id: str,
    error_code: str,
    *,
    warnings: tuple[str, ...] = (),
    session_id: str | None = None,
    stats: dict[str, Any] | None = None,
) -> PacketResult:
    return PacketResult(
        packet_id=packet_id,
        complete=False,
        findings=(),
        error_code=error_code,
        warnings=warnings,
        session_id=session_id,
        stats={} if stats is None else stats,
    )


def _schema_failure_stats(
    outer: dict[str, Any],
    raw_response: str,
    validation_errors: list[dict[str, Any]],
) -> dict[str, Any]:
    stats = outer.get("stats", {})
    normalized = dict(stats) if isinstance(stats, dict) else {}
    normalized["validation_errors"] = validation_errors
    normalized["raw_response"] = raw_response
    return normalized


def _normalized_validation_errors(exc: ValidationError) -> list[dict[str, Any]]:
    return json.loads(json.dumps(exc.errors(), default=str))


def _preflight_failure(
    error_code: str,
    *,
    executable: str | None = None,
    version: str | None = None,
    model: str | None = None,
    warnings: tuple[str, ...] = (),
) -> GeminiPreflight:
    return GeminiPreflight(
        complete=False,
        executable=executable,
        version=version,
        model=model,
        error_code=error_code,
        warnings=warnings,
    )


def _outer_warnings(outer: Mapping[str, Any]) -> tuple[str, ...]:
    warnings = outer.get("warnings")
    if warnings:
        return ("gemini_warnings_present",)
    return ()


def _add_warning(warnings: tuple[str, ...], warning: str) -> tuple[str, ...]:
    if warning in warnings:
        return warnings
    return (*warnings, warning)


def _envelope_model_mismatch(outer: Mapping[str, Any], expected_model: str) -> bool:
    declared_model = outer.get("model")
    if isinstance(declared_model, str) and declared_model != expected_model:
        return True
    stats = outer.get("stats")
    if not isinstance(stats, Mapping):
        return False
    models = stats.get("models")
    return isinstance(models, Mapping) and any(model != expected_model for model in models)


def _sanitized_environment(environ: Mapping[str, str]) -> dict[str, str]:
    sanitized = {name: value for name, value in environ.items() if name not in SANITIZED_ENV_VARS}
    sanitized["GEMINI_TELEMETRY_ENABLED"] = "false"
    sanitized["GEMINI_TELEMETRY_TRACES_ENABLED"] = "false"
    return sanitized


def _gemini_error_code(error: Any) -> str:
    if not isinstance(error, Mapping):
        return "gemini_error"
    error_type = str(error.get("type", "")).lower()
    message = str(error.get("message", "")).lower()
    code = str(error.get("code", ""))
    if code == "429" or "quota" in error_type or "quota" in message:
        return "quota_exhausted"
    if code in {"401", "403"} or any(
        marker in error_type or marker in message
        for marker in ("auth", "unauthenticated", "login", "credential")
    ):
        return "authentication_failed"
    if code == "404" or any(
        marker in error_type or marker in message for marker in ("model", "not found")
    ):
        return "model_unavailable"
    return "gemini_error"


def _process_failure_code(stdout: str | None, stderr: str | None) -> str:
    combined = f"{stdout or ''}\n{stderr or ''}".lower()
    if "quota" in combined or "429" in combined:
        return "quota_exhausted"
    if any(marker in combined for marker in ("auth", "unauthenticated", "login", "credential")):
        return "authentication_failed"
    if "model" in combined or "not found" in combined:
        return "model_unavailable"
    return "gemini_process_failed"
