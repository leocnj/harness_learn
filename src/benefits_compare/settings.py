from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

TIMEOUT_MIN_SECONDS = 30
TIMEOUT_MAX_SECONDS = 600
DEFAULT_MAX_PACKET_CHARS = 40_000
DEFAULT_MAX_ABSENCE_PACKET_CHARS = 24_000
MAX_PACKET_CHARS_MIN = 1_000
MAX_PACKET_CHARS_MAX = 1_000_000
MAX_ATTEMPTS_MIN = 1
MAX_ATTEMPTS_MAX = 3
MAX_ABSENCE_PACKET_CHARS_MIN = 1_000
MAX_ABSENCE_PACKET_CHARS_MAX = 40_000
DEFAULT_OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1/chat/completions"

PROHIBITED_AUTH_VARS = (
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "GOOGLE_CLOUD_PROJECT",
    "GOOGLE_CLOUD_PROJECT_ID",
    "GOOGLE_GENAI_USE_VERTEXAI",
    "GOOGLE_VERTEX_AI_PROJECT",
    "GOOGLE_VERTEX_AI_LOCATION",
    "GOOGLE_VERTEX_BASE_URL",
    "GCLOUD_PROJECT",
    "GOOGLE_CLOUD_QUOTA_PROJECT",
    "OTLP_GOOGLE_CLOUD_PROJECT",
)

LEGACY_PROVIDER_VARS = (
    "BENEFITS_COMPARE_" + "PROVIDER",
    "BENEFITS_COMPARE_AGY_BIN",
    "BENEFITS_COMPARE_AGY_MODEL",
    "BENEFITS_COMPARE_GEMINI_BIN",
    "BENEFITS_COMPARE_MODEL",
    "BENEFITS_COMPARE_ATTEMPTS",
)


class ConfigurationError(ValueError):
    pass


@dataclass(frozen=True)
class HarnessSettings:
    # Empty defaults keep deterministic alignment helpers constructible. The
    # CLI boundary and ``from_env`` always require both OpenRouter values.
    openrouter_api_key: str = ""
    openrouter_model: str = ""
    openrouter_base_url: str = DEFAULT_OPENROUTER_BASE_URL
    packet_timeout_seconds: int = 180
    max_packet_attempts: int = 2
    max_packet_chars: int = DEFAULT_MAX_PACKET_CHARS
    max_absence_packet_chars: int = DEFAULT_MAX_ABSENCE_PACKET_CHARS
    alignment_threshold: float = 0.72
    ambiguity_margin: float = 0.08

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> HarnessSettings:
        values = os.environ if env is None else env
        legacy = tuple(
            name
            for name in (*LEGACY_PROVIDER_VARS, *PROHIBITED_AUTH_VARS)
            if values.get(name)
        )
        if legacy:
            raise ConfigurationError(
                f"Legacy provider or authentication variables are no longer supported: "
                f"{', '.join(legacy)}"
            )

        api_key = values.get("OPENROUTER_API_KEY", "").strip()
        if not api_key:
            raise ConfigurationError("OPENROUTER_API_KEY is required")
        model = values.get("BENEFITS_COMPARE_OPENROUTER_MODEL", "").strip()
        if not model:
            raise ConfigurationError("BENEFITS_COMPARE_OPENROUTER_MODEL is required")

        base_url = values.get("BENEFITS_COMPARE_OPENROUTER_BASE_URL", DEFAULT_OPENROUTER_BASE_URL)
        if not base_url.startswith("https://"):
            raise ConfigurationError("BENEFITS_COMPARE_OPENROUTER_BASE_URL must use https")

        return cls(
            openrouter_api_key=api_key,
            openrouter_model=model,
            openrouter_base_url=base_url,
            packet_timeout_seconds=_parse_bounded_int(
                values,
                "BENEFITS_COMPARE_TIMEOUT",
                default=180,
                minimum=TIMEOUT_MIN_SECONDS,
                maximum=TIMEOUT_MAX_SECONDS,
            ),
            max_packet_attempts=_parse_bounded_int(
                values,
                "BENEFITS_COMPARE_OPENROUTER_ATTEMPTS",
                default=2,
                minimum=MAX_ATTEMPTS_MIN,
                maximum=MAX_ATTEMPTS_MAX,
            ),
            max_packet_chars=_parse_bounded_int(
                values,
                "BENEFITS_COMPARE_MAX_PACKET_CHARS",
                default=DEFAULT_MAX_PACKET_CHARS,
                minimum=MAX_PACKET_CHARS_MIN,
                maximum=MAX_PACKET_CHARS_MAX,
            ),
            max_absence_packet_chars=_parse_bounded_int(
                values,
                "BENEFITS_COMPARE_MAX_ABSENCE_PACKET_CHARS",
                default=DEFAULT_MAX_ABSENCE_PACKET_CHARS,
                minimum=MAX_ABSENCE_PACKET_CHARS_MIN,
                maximum=MAX_ABSENCE_PACKET_CHARS_MAX,
            ),
        )


def _parse_bounded_int(
    values: Mapping[str, str],
    env_name: str,
    *,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    raw_value = values.get(env_name)
    if raw_value is None:
        return default

    try:
        parsed = int(raw_value)
    except ValueError as exc:
        raise ConfigurationError(f"{env_name} must be an integer") from exc

    if parsed < minimum or parsed > maximum:
        raise ConfigurationError(f"{env_name} must be between {minimum} and {maximum}")
    return parsed
