from __future__ import annotations

import pytest

from benefits_compare.settings import ConfigurationError, HarnessSettings


def test_settings_pin_subscription_flash() -> None:
    settings = HarnessSettings.from_env({})

    assert settings.provider == "antigravity"
    assert settings.antigravity_executable == "agy"
    assert settings.antigravity_model == "Gemini 3.5 Flash (High)"
    assert settings.gemini_executable == "gemini"
    assert settings.gemini_model == "gemini-3.5-flash"
    assert settings.allow_paid_overage is False
    assert settings.packet_timeout_seconds == 180
    assert settings.max_packet_attempts == 2
    assert settings.max_packet_chars == 40_000
    assert settings.alignment_threshold == 0.72
    assert settings.ambiguity_margin == 0.08


def test_settings_allow_bounded_runtime_overrides() -> None:
    settings = HarnessSettings.from_env(
        {
            "BENEFITS_COMPARE_GEMINI_BIN": "/usr/local/bin/gemini",
            "BENEFITS_COMPARE_MODEL": "gemini-3.5-flash",
            "BENEFITS_COMPARE_TIMEOUT": "300",
            "BENEFITS_COMPARE_ATTEMPTS": "4",
            "BENEFITS_COMPARE_MAX_PACKET_CHARS": "60000",
        }
    )

    assert settings.gemini_executable == "/usr/local/bin/gemini"
    assert settings.gemini_model == "gemini-3.5-flash"
    assert settings.packet_timeout_seconds == 300
    assert settings.max_packet_attempts == 4
    assert settings.max_packet_chars == 60_000


def test_settings_allow_explicit_provider_and_antigravity_overrides() -> None:
    settings = HarnessSettings.from_env(
        {
            "BENEFITS_COMPARE_PROVIDER": "gemini-cli",
            "BENEFITS_COMPARE_AGY_BIN": "/usr/local/bin/agy",
            "BENEFITS_COMPARE_AGY_MODEL": "Gemini 3.5 Flash (Medium)",
        }
    )

    assert settings.provider == "gemini-cli"
    assert settings.antigravity_executable == "/usr/local/bin/agy"
    assert settings.antigravity_model == "Gemini 3.5 Flash (Medium)"


def test_settings_reject_unknown_provider() -> None:
    with pytest.raises(ConfigurationError, match="BENEFITS_COMPARE_PROVIDER"):
        HarnessSettings.from_env({"BENEFITS_COMPARE_PROVIDER": "unknown"})


@pytest.mark.parametrize(
    "env_name",
    [
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "GOOGLE_CLOUD_PROJECT",
        "GOOGLE_CLOUD_PROJECT_ID",
    ],
)
def test_api_credentials_are_rejected(monkeypatch: pytest.MonkeyPatch, env_name: str) -> None:
    for name in (
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "GOOGLE_CLOUD_PROJECT",
        "GOOGLE_CLOUD_PROJECT_ID",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(env_name, "present-but-never-read")

    with pytest.raises(ConfigurationError, match=env_name):
        HarnessSettings.from_env()


@pytest.mark.parametrize("raw_value", ["auto", "gemini-2.5-pro", "Gemini-3.5-Flash", ""])
def test_model_override_must_pin_exact_flash(raw_value: str) -> None:
    with pytest.raises(ConfigurationError, match="BENEFITS_COMPARE_MODEL"):
        HarnessSettings.from_env({"BENEFITS_COMPARE_MODEL": raw_value})


@pytest.mark.parametrize(
    ("env_name", "raw_value"),
    [
        ("BENEFITS_COMPARE_TIMEOUT", "29"),
        ("BENEFITS_COMPARE_TIMEOUT", "601"),
        ("BENEFITS_COMPARE_ATTEMPTS", "0"),
        ("BENEFITS_COMPARE_ATTEMPTS", "6"),
        ("BENEFITS_COMPARE_MAX_PACKET_CHARS", "999"),
        ("BENEFITS_COMPARE_MAX_PACKET_CHARS", "1000001"),
    ],
)
def test_runtime_overrides_must_stay_within_bounds(env_name: str, raw_value: str) -> None:
    with pytest.raises(ConfigurationError, match=env_name):
        HarnessSettings.from_env({env_name: raw_value})
