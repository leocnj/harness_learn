from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field

from packaging.version import Version

PROHIBITED_AUTH_VARS = (
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "GOOGLE_CLOUD_PROJECT",
    "GOOGLE_CLOUD_PROJECT_ID",
)

TIMEOUT_MIN_SECONDS = 30
TIMEOUT_MAX_SECONDS = 600
ATTEMPTS_MIN = 1
ATTEMPTS_MAX = 5
DEFAULT_MAX_PACKET_CHARS = 40_000
MAX_PACKET_CHARS_MIN = 1_000
MAX_PACKET_CHARS_MAX = 1_000_000
PINNED_GEMINI_MODEL = "gemini-3.5-flash"
PROVIDER_ANTIGRAVITY = "antigravity"
PROVIDER_GEMINI_CLI = "gemini-cli"
SUPPORTED_PROVIDERS = (PROVIDER_ANTIGRAVITY, PROVIDER_GEMINI_CLI)
DEFAULT_ANTIGRAVITY_MODEL = "Gemini 3.5 Flash (High)"


class ConfigurationError(ValueError):
    pass


@dataclass(frozen=True)
class HarnessSettings:
    provider: str = PROVIDER_ANTIGRAVITY
    antigravity_executable: str = "agy"
    antigravity_model: str = DEFAULT_ANTIGRAVITY_MODEL
    gemini_executable: str = "gemini"
    gemini_model: str = PINNED_GEMINI_MODEL
    minimum_antigravity_version: Version = field(default_factory=lambda: Version("1.1.4"))
    minimum_gemini_version: Version = field(default_factory=lambda: Version("0.46.0"))
    allow_paid_overage: bool = False
    packet_timeout_seconds: int = 180
    max_packet_attempts: int = 2
    max_packet_chars: int = DEFAULT_MAX_PACKET_CHARS
    alignment_threshold: float = 0.72
    ambiguity_margin: float = 0.08

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> HarnessSettings:
        values = os.environ if env is None else env
        blocked = tuple(name for name in PROHIBITED_AUTH_VARS if values.get(name))
        if blocked:
            raise ConfigurationError(
                f"Prohibited Gemini authentication variables: {', '.join(blocked)}"
            )
        gemini_model = values.get("BENEFITS_COMPARE_MODEL", PINNED_GEMINI_MODEL)
        if gemini_model != PINNED_GEMINI_MODEL:
            raise ConfigurationError(
                f"BENEFITS_COMPARE_MODEL must be exactly {PINNED_GEMINI_MODEL}"
            )
        provider = values.get("BENEFITS_COMPARE_PROVIDER", PROVIDER_ANTIGRAVITY)
        if provider not in SUPPORTED_PROVIDERS:
            supported = ", ".join(SUPPORTED_PROVIDERS)
            raise ConfigurationError(f"BENEFITS_COMPARE_PROVIDER must be one of: {supported}")
        return cls(
            provider=provider,
            antigravity_executable=values.get("BENEFITS_COMPARE_AGY_BIN", "agy"),
            antigravity_model=values.get("BENEFITS_COMPARE_AGY_MODEL", DEFAULT_ANTIGRAVITY_MODEL),
            gemini_executable=values.get("BENEFITS_COMPARE_GEMINI_BIN", "gemini"),
            gemini_model=gemini_model,
            packet_timeout_seconds=_parse_bounded_int(
                values,
                "BENEFITS_COMPARE_TIMEOUT",
                default=180,
                minimum=TIMEOUT_MIN_SECONDS,
                maximum=TIMEOUT_MAX_SECONDS,
            ),
            max_packet_attempts=_parse_bounded_int(
                values,
                "BENEFITS_COMPARE_ATTEMPTS",
                default=2,
                minimum=ATTEMPTS_MIN,
                maximum=ATTEMPTS_MAX,
            ),
            max_packet_chars=_parse_bounded_int(
                values,
                "BENEFITS_COMPARE_MAX_PACKET_CHARS",
                default=DEFAULT_MAX_PACKET_CHARS,
                minimum=MAX_PACKET_CHARS_MIN,
                maximum=MAX_PACKET_CHARS_MAX,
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
