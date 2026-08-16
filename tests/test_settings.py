from __future__ import annotations

import pytest

from benefits_compare.settings import ConfigurationError, HarnessSettings


def test_openrouter_requires_key_and_explicit_model() -> None:
    with pytest.raises(ConfigurationError, match="OPENROUTER_API_KEY is required"):
        HarnessSettings.from_env({"BENEFITS_COMPARE_OPENROUTER_MODEL": "vendor/model"})
    with pytest.raises(ConfigurationError, match="BENEFITS_COMPARE_OPENROUTER_MODEL is required"):
        HarnessSettings.from_env({"OPENROUTER_API_KEY": "test-key"})


def test_openrouter_settings_have_safe_defaults() -> None:
    settings = HarnessSettings.from_env(
        {
            "OPENROUTER_API_KEY": "test-key",
            "BENEFITS_COMPARE_OPENROUTER_MODEL": "vendor/model",
        }
    )

    assert settings.openrouter_api_key == "test-key"
    assert settings.openrouter_model == "vendor/model"
    assert settings.openrouter_base_url == "https://openrouter.ai/api/v1/chat/completions"
    assert settings.packet_timeout_seconds == 180
    assert settings.max_packet_attempts == 2
    assert settings.max_packet_chars == 40_000
    assert settings.max_absence_packet_chars == 24_000
    assert settings.alignment_threshold == 0.72
    assert settings.ambiguity_margin == 0.08


def test_settings_allow_only_bounded_openrouter_overrides() -> None:
    settings = HarnessSettings.from_env(
        {
            "OPENROUTER_API_KEY": "test-key",
            "BENEFITS_COMPARE_OPENROUTER_MODEL": "vendor/model",
            "BENEFITS_COMPARE_TIMEOUT": "300",
            "BENEFITS_COMPARE_MAX_PACKET_CHARS": "60000",
            "BENEFITS_COMPARE_MAX_ABSENCE_PACKET_CHARS": "18000",
            "BENEFITS_COMPARE_OPENROUTER_ATTEMPTS": "3",
            "BENEFITS_COMPARE_OPENROUTER_BASE_URL": "https://example.test/chat",
        }
    )

    assert settings.packet_timeout_seconds == 300
    assert settings.max_packet_attempts == 3
    assert settings.max_packet_chars == 60_000
    assert settings.max_absence_packet_chars == 18_000
    assert settings.openrouter_base_url == "https://example.test/chat"


@pytest.mark.parametrize(
    "env_name",
    [
        "BENEFITS_COMPARE_" + "PROVIDER",
        "BENEFITS_COMPARE_AGY_BIN",
        "BENEFITS_COMPARE_AGY_MODEL",
        "BENEFITS_COMPARE_GEMINI_BIN",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "GOOGLE_CLOUD_PROJECT",
        "GOOGLE_CLOUD_PROJECT_ID",
    ],
)
def test_legacy_provider_settings_are_rejected(env_name: str) -> None:
    with pytest.raises(ConfigurationError, match="no longer supported"):
        HarnessSettings.from_env(
            {
                "OPENROUTER_API_KEY": "test-key",
                "BENEFITS_COMPARE_OPENROUTER_MODEL": "vendor/model",
                env_name: "legacy-value",
            }
        )


@pytest.mark.parametrize(
    ("env_name", "raw_value"),
    [
        ("BENEFITS_COMPARE_TIMEOUT", "29"),
        ("BENEFITS_COMPARE_TIMEOUT", "601"),
        ("BENEFITS_COMPARE_MAX_PACKET_CHARS", "999"),
        ("BENEFITS_COMPARE_MAX_PACKET_CHARS", "1000001"),
        ("BENEFITS_COMPARE_MAX_ABSENCE_PACKET_CHARS", "999"),
        ("BENEFITS_COMPARE_MAX_ABSENCE_PACKET_CHARS", "40001"),
        ("BENEFITS_COMPARE_OPENROUTER_ATTEMPTS", "0"),
        ("BENEFITS_COMPARE_OPENROUTER_ATTEMPTS", "4"),
    ],
)
def test_runtime_overrides_must_stay_within_bounds(env_name: str, raw_value: str) -> None:
    with pytest.raises(ConfigurationError, match=env_name):
        HarnessSettings.from_env(
            {
                "OPENROUTER_API_KEY": "test-key",
                "BENEFITS_COMPARE_OPENROUTER_MODEL": "vendor/model",
                env_name: raw_value,
            }
        )


def test_legacy_attempt_override_is_rejected() -> None:
    with pytest.raises(ConfigurationError, match="BENEFITS_COMPARE_ATTEMPTS"):
        HarnessSettings.from_env(
            {
                "OPENROUTER_API_KEY": "test-key",
                "BENEFITS_COMPARE_OPENROUTER_MODEL": "vendor/model",
                "BENEFITS_COMPARE_ATTEMPTS": "2",
            }
        )
