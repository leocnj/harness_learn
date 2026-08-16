from __future__ import annotations

import io
import json
from collections.abc import Mapping
from urllib.error import HTTPError, URLError

import pytest

from benefits_compare.contracts import AssessmentPacket
from benefits_compare.openrouter import OpenRouterRunner, build_request_body
from benefits_compare.settings import HarnessSettings


def settings(*, attempts: int = 2) -> HarnessSettings:
    return HarnessSettings(
        openrouter_api_key="test-key",
        openrouter_model="vendor/model",
        packet_timeout_seconds=180,
        max_packet_attempts=attempts,
    )


def packet() -> AssessmentPacket:
    return AssessmentPacket(
        packet_id="packet-1",
        top_level_section="coverage",
        alignment_ids=(),
        candidates=(),
        evidence=(),
        rubric="Do not expose /Users/leichen/old.pdf in the request.",
        response_schema={
            "type": "object",
            "required": ["packet_id", "findings"],
            "properties": {"packet_id": {"type": "string"}, "findings": {"type": "array"}},
        },
    )


class Response:
    def __init__(self, payload: object) -> None:
        self.payload = json.dumps(payload).encode()

    def read(self) -> bytes:
        return self.payload

    def close(self) -> None:
        pass


class RecordingTransport:
    def __init__(self, payload: object | None = None) -> None:
        self.requests = []
        self.payload = payload or {
            "id": "request-1",
            "model": "vendor/model",
            "usage": {"prompt_tokens": 10, "completion_tokens": 2},
            "choices": [{"message": {"content": '{"packet_id":"packet-1","findings":[]}'}}],
        }

    def __call__(self, request, timeout: int) -> Response:
        self.requests.append(request)
        assert timeout == 180
        return Response(self.payload)


def test_packet_request_is_bounded_and_does_not_leak_local_paths() -> None:
    transport = RecordingTransport()
    runner = OpenRouterRunner(settings(), transport=transport)

    result = runner.run(packet())

    request = transport.requests[0]
    body = json.loads(request.data)
    assert request.full_url == "https://openrouter.ai/api/v1/chat/completions"
    assert request.get_header("Authorization") == "Bearer test-key"
    assert body["model"] == "vendor/model"
    assert body["response_format"]["type"] == "json_schema"
    assert "packet-1" in body["messages"][1]["content"]
    assert "/Users/" not in body["messages"][1]["content"]
    assert ".pdf" not in body["messages"][1]["content"]
    assert result.complete is True
    assert result.stats == {
        "model": "vendor/model",
        "request_id": "request-1",
        "usage": {"prompt_tokens": 10, "completion_tokens": 2},
    }


def test_response_body_read_logs_safe_progress(caplog) -> None:
    caplog.set_level("INFO", logger="benefits_compare.openrouter")

    OpenRouterRunner(settings(), transport=RecordingTransport()).run(packet())

    messages = "\n".join(record.getMessage() for record in caplog.records)
    assert "OpenRouter response body read started" in messages
    assert "OpenRouter response body read completed" in messages
    assert "response_bytes=" in messages
    assert "packet-1" in messages
    assert "findings" not in messages


def test_preflight_is_local_and_does_not_call_transport() -> None:
    transport = RecordingTransport()
    runner = OpenRouterRunner(settings(), transport=transport)

    preflight = runner.preflight()

    assert preflight.complete is True
    assert preflight.executable == "openrouter"
    assert preflight.version == "chat-completions"
    assert preflight.model == "vendor/model"
    assert transport.requests == []


@pytest.mark.parametrize(
    ("status", "error_code"),
    [(401, "openrouter_auth_failed"), (402, "openrouter_credit_or_payment_required")],
)
def test_non_retryable_http_failures_are_not_retried(status: int, error_code: str) -> None:
    class FailingTransport:
        def __init__(self) -> None:
            self.calls = 0

        def __call__(self, request, timeout: int):
            self.calls += 1
            raise HTTPError(request.full_url, status, "provider failure", {}, io.BytesIO())

    transport = FailingTransport()
    result = OpenRouterRunner(settings(attempts=2), transport=transport).run(packet())

    assert result.complete is False
    assert result.error_code == error_code
    assert transport.calls == 1
    assert result.stats == {"http_status": status}


@pytest.mark.parametrize("failure", ["network", 408, 429, 500])
def test_transient_failures_retry_once_then_succeed(failure: str | int) -> None:
    class FlakyTransport:
        def __init__(self) -> None:
            self.calls = 0

        def __call__(self, request, timeout: int) -> Response:
            self.calls += 1
            if self.calls == 1:
                if failure == "network":
                    raise URLError("temporary network failure")
                raise HTTPError(request.full_url, failure, "temporary provider failure", {}, io.BytesIO())
            return Response(
                {
                    "id": "request-1",
                    "model": "vendor/model",
                    "usage": {"prompt_tokens": 10, "completion_tokens": 2},
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {"content": '{"packet_id":"packet-1","findings":[]}'},
                        }
                    ],
                }
            )

    sleeps: list[float] = []
    transport = FlakyTransport()
    result = OpenRouterRunner(
        settings(attempts=2), transport=transport, sleep=sleeps.append
    ).run(packet())

    assert result.complete is True
    assert transport.calls == 2
    assert sleeps == [1.0]
    assert result.stats["retry_attempts"] == 1


def test_network_and_timeout_failures_are_safe() -> None:
    class NetworkFailure:
        def __call__(self, request, timeout: int):
            raise URLError("temporary network failure")

    class TimeoutFailure:
        def __call__(self, request, timeout: int):
            raise TimeoutError("request exceeded timeout")

    network = OpenRouterRunner(settings(), transport=NetworkFailure()).run(packet())
    timeout = OpenRouterRunner(settings(), transport=TimeoutFailure()).run(packet())

    assert network.error_code == "openrouter_network_error"
    assert timeout.error_code == "openrouter_timeout"
    assert "temporary network" not in str(network.stats)
    assert "request exceeded" not in str(timeout.stats)


@pytest.mark.parametrize(
    "payload",
    [
        {"model": "vendor/model", "choices": []},
        {"model": "vendor/model", "choices": [{"message": {}}]},
        {"model": "vendor/model", "choices": [{"message": {"content": 12}}]},
    ],
)
def test_malformed_provider_responses_are_incomplete(payload: Mapping[str, object]) -> None:
    result = OpenRouterRunner(settings(), transport=RecordingTransport(payload)).run(packet())

    assert result.complete is False
    assert result.error_code == "openrouter_malformed_response"
    assert result.stats == {}


def test_non_json_content_is_malformed_without_persisting_content() -> None:
    payload = {"model": "vendor/model", "choices": [{"message": {"content": "secret"}}]}

    result = OpenRouterRunner(settings(), transport=RecordingTransport(payload)).run(packet())

    assert result.complete is False
    assert result.error_code == "openrouter_malformed_response"
    assert "secret" not in str(result.stats)


def test_schema_invalid_model_json_is_not_accepted() -> None:
    payload = {
        "model": "vendor/model",
        "choices": [{"message": {"content": '{"packet_id":"packet-1","findings":[{}]}'}}],
    }

    result = OpenRouterRunner(settings(), transport=RecordingTransport(payload)).run(packet())

    assert result.complete is False
    assert result.error_code == "openrouter_schema_invalid"
    assert "raw_response" not in result.stats


def test_provider_reported_model_must_match_requested_model() -> None:
    payload = {
        "model": "other/model",
        "choices": [{"message": {"content": '{"packet_id":"packet-1","findings":[]}'}}],
    }

    result = OpenRouterRunner(settings(), transport=RecordingTransport(payload)).run(packet())

    assert result.complete is False
    assert result.error_code == "openrouter_model_mismatch"


def test_finish_reasons_are_recorded_without_response_text() -> None:
    payload = {
        "model": "vendor/model",
        "choices": [
            {
                "finish_reason": "length",
                "native_finish_reason": "max_tokens",
                "message": {"content": '{"packet_id":"packet-1","findings":[]}'},
            }
        ],
    }

    result = OpenRouterRunner(settings(), transport=RecordingTransport(payload)).run(packet())

    assert result.complete is True
    assert result.stats["finish_reason"] == "length"
    assert result.stats["native_finish_reason"] == "max_tokens"
    assert "content" not in result.stats


def test_build_request_body_contains_only_expected_provider_fields() -> None:
    body = build_request_body(packet(), "vendor/model")

    assert set(body) == {
        "model",
        "messages",
        "response_format",
        "plugins",
        "temperature",
        "stream",
        "max_tokens",
        "provider",
    }
    assert body["temperature"] == 0
    assert body["stream"] is False
    assert body["max_tokens"] == 4096
    assert body["provider"] == {"require_parameters": True}
    assert body["plugins"] == [{"id": "response-healing"}]
    assert body["messages"][0]["role"] == "system"
    assert body["messages"][1]["role"] == "user"
