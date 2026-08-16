from __future__ import annotations

import json
import re
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any, Protocol
from urllib.error import HTTPError, URLError

from benefits_compare.assessment_result import packet_result_from_payload
from benefits_compare.contracts import AssessmentPacket, LlmPreflight, PacketResult
from benefits_compare.settings import HarnessSettings

SYSTEM_INSTRUCTION = (
    "You are a constrained semantic reviewer. Review only the supplied assessment packet. "
    "Return exactly one JSON object matching the supplied JSON schema. Use only supplied "
    "evidence IDs, account for every deterministic candidate, and return no prose."
)

HttpTransport = Callable[[urllib.request.Request, int], Any]


class _Response(Protocol):
    def read(self) -> bytes: ...


class OpenRouterRunner:
    def __init__(
        self,
        settings: HarnessSettings,
        *,
        transport: HttpTransport | None = None,
    ) -> None:
        self.settings = settings
        self.transport = _default_transport if transport is None else transport

    def preflight(self) -> LlmPreflight:
        if not self.settings.openrouter_api_key:
            return _preflight_failure("openrouter_api_key_missing", model=self.settings.openrouter_model)
        if not self.settings.openrouter_model:
            return _preflight_failure("openrouter_model_missing")
        return LlmPreflight(
            complete=True,
            executable="openrouter",
            version="chat-completions",
            model=self.settings.openrouter_model,
            error_code=None,
        )

    def run(self, packet: AssessmentPacket) -> PacketResult:
        if not self.settings.openrouter_api_key or not self.settings.openrouter_model:
            return _packet_failure(packet.packet_id, "openrouter_configuration_invalid")

        body = build_request_body(packet, self.settings.openrouter_model)
        user_content = body["messages"][1]["content"]
        if not isinstance(user_content, str) or len(user_content) > self.settings.max_packet_chars:
            return _packet_failure(packet.packet_id, "packet_too_large")

        request = urllib.request.Request(
            self.settings.openrouter_base_url,
            data=json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
            headers={
                "Accept": "application/json",
                "Authorization": f"Bearer {self.settings.openrouter_api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            response = self.transport(request, self.settings.packet_timeout_seconds)
            try:
                raw_body = response.read()
            finally:
                close = getattr(response, "close", None)
                if callable(close):
                    close()
        except HTTPError as exc:
            return _packet_failure(packet.packet_id, _http_error_code(exc.code))
        except TimeoutError:
            return _packet_failure(packet.packet_id, "openrouter_timeout")
        except URLError:
            return _packet_failure(packet.packet_id, "openrouter_network_error")
        except OSError:
            return _packet_failure(packet.packet_id, "openrouter_network_error")

        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return _packet_failure(packet.packet_id, "openrouter_malformed_response")
        if not isinstance(payload, Mapping):
            return _packet_failure(packet.packet_id, "openrouter_malformed_response")

        reported_model = payload.get("model")
        if reported_model is not None and reported_model != self.settings.openrouter_model:
            return _packet_failure(packet.packet_id, "openrouter_model_mismatch")
        return packet_result_from_openrouter(payload, packet)


def build_request_body(packet: AssessmentPacket, model: str) -> dict[str, object]:
    return {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_INSTRUCTION},
            {"role": "user", "content": _safe_packet_json(packet)},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "benefits_assessment",
                "strict": True,
                "schema": packet.response_schema,
            },
        },
        "temperature": 0,
    }


def packet_result_from_openrouter(
    payload: Mapping[str, object], packet: AssessmentPacket
) -> PacketResult:
    stats = _safe_stats(payload)
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return _packet_failure(packet.packet_id, "openrouter_malformed_response")
    choice = choices[0]
    if not isinstance(choice, Mapping):
        return _packet_failure(packet.packet_id, "openrouter_malformed_response")
    message = choice.get("message")
    if not isinstance(message, Mapping):
        return _packet_failure(packet.packet_id, "openrouter_malformed_response")
    content = message.get("content")
    if not isinstance(content, str):
        return _packet_failure(packet.packet_id, "openrouter_malformed_response")
    try:
        inner_payload = json.loads(content)
    except json.JSONDecodeError:
        return _packet_failure(packet.packet_id, "openrouter_malformed_response")
    if not isinstance(inner_payload, dict):
        return _packet_failure(packet.packet_id, "openrouter_malformed_response")

    result = packet_result_from_payload(inner_payload, packet, stats=stats)
    if result.complete:
        return result
    safe_stats = dict(result.stats)
    safe_stats.pop("raw_response", None)
    return result.model_copy(
        update={
            "error_code": "openrouter_schema_invalid",
            "stats": safe_stats,
        }
    )


def _default_transport(request: urllib.request.Request, timeout: int) -> _Response:
    return urllib.request.urlopen(request, timeout=timeout)


def _safe_packet_json(packet: AssessmentPacket) -> str:
    serialized = packet.model_dump_json()
    serialized = re.sub(
        r"(?i)(?:[a-z]:)?(?:/|\\\\)[^\"\s]*?\.pdf",
        "[LOCAL_PDF_REDACTED]",
        serialized,
    )
    serialized = re.sub(r"(?i)(?<![a-z0-9])[^\"\s/]+\.pdf", "[PDF_REFERENCE_REDACTED]", serialized)
    return serialized.replace("/Users/", "[LOCAL_PATH_REDACTED]/")


def _safe_stats(payload: Mapping[str, object]) -> dict[str, Any]:
    stats: dict[str, Any] = {}
    model = payload.get("model")
    if isinstance(model, str):
        stats["model"] = model
    request_id = payload.get("id")
    if isinstance(request_id, str):
        stats["request_id"] = request_id
    usage = payload.get("usage")
    if isinstance(usage, Mapping):
        stats["usage"] = dict(usage)
    return stats


def _http_error_code(status: int) -> str:
    if status == 401:
        return "openrouter_auth_failed"
    if status == 402:
        return "openrouter_credit_or_payment_required"
    if status == 408:
        return "openrouter_timeout"
    if status == 429:
        return "openrouter_rate_limited"
    return "openrouter_http_error"


def _preflight_failure(error_code: str, *, model: str | None = None) -> LlmPreflight:
    return LlmPreflight(
        complete=False,
        executable="openrouter",
        version="chat-completions",
        model=model,
        error_code=error_code,
    )


def _packet_failure(packet_id: str, error_code: str) -> PacketResult:
    return PacketResult(
        packet_id=packet_id,
        complete=False,
        findings=(),
        error_code=error_code,
        session_id=None,
        stats={},
    )
