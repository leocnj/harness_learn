from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).parents[1]
SKILL = ROOT / "skills" / "benefits-booklet-compare" / "SKILL.md"
README = ROOT / "README.md"


def test_skill_contains_required_evidence_boundaries() -> None:
    text = SKILL.read_text()

    for phrase in (
        "--old",
        "--new",
        "--data-classification",
        "--model",
        "run.json",
        "incomplete",
        "Critical",
        "High",
        "partial",
        "conflicting",
        "investigate",
        "broker confirmation",
        "PDF page",
        "not client-ready",
        "reinterpret incomplete coverage as absence",
    ):
        assert phrase in text
    assert "GEMINI_API_KEY" not in text


def test_skill_presents_one_bounded_operator_command() -> None:
    text = SKILL.read_text()

    assert "benefits-compare" in text
    assert "--data-classification approved-internal" in text
    assert "gemini-3.5-flash" in text
    assert "Sign in with Google" in text
    assert "/stats model" in text


def test_readme_covers_setup_boundaries_exit_codes_and_artifacts() -> None:
    text = README.read_text()

    for phrase in (
        "uv sync",
        "gemini --version",
        "Sign in with Google",
        "/stats model",
        "gemini-3.5-flash",
        "employer approval",
        "Exit 0",
        "Exit 1",
        "Exit 2",
        "Exit 3",
        "findings.json",
        "broker-review.md",
        "run.json",
        "evidence/",
    ):
        assert phrase in text


def test_readme_does_not_publish_auth_secret_variable_names() -> None:
    assert "GEMINI_API_KEY" not in README.read_text()
