from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).parents[1]
SKILL = ROOT / "skills" / "benefits-booklet-compare" / "SKILL.md"
README = ROOT / "README.md"


def _operator_text() -> str:
    paths = [README, SKILL, ROOT / "benchmarks" / "old-national-2025-2026" / "README.md"]
    return "\n".join(path.read_text() for path in paths)


def _tracked_runtime_text() -> str:
    roots = (
        ROOT / "src",
        ROOT / "tests",
        ROOT / "README.md",
        ROOT / "skills",
        ROOT / "pyproject.toml",
        ROOT / "benchmarks",
    )
    files = []
    for root in roots:
        if root.is_file():
            files.append(root)
        elif root.is_dir():
            files.extend(
                path
                for path in root.rglob("*")
                if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc"
            )
    return "\n".join(path.read_text(errors="ignore") for path in files)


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
        "OpenRouter",
        "OPENROUTER_API_KEY",
    ):
        assert phrase in text
    assert "GEMINI_API_KEY" not in text


def test_skill_presents_one_bounded_operator_command() -> None:
    text = SKILL.read_text()

    assert "benefits-compare" in text
    assert "--data-classification approved-internal" in text
    assert "BENEFITS_COMPARE_OPENROUTER_MODEL" in text
    assert ".env.example" in text


def test_readme_covers_setup_boundaries_exit_codes_and_artifacts() -> None:
    text = README.read_text()

    for phrase in (
        "uv sync",
        "OpenRouter",
        "OPENROUTER_API_KEY",
        "BENEFITS_COMPARE_OPENROUTER_MODEL",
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


def test_no_runtime_module_or_doc_advertises_legacy_llm_provider() -> None:
    tracked_text = _tracked_runtime_text()
    assert "Gemini" + "CliRunner" not in tracked_text
    assert "Antigravity" + "CliRunner" not in tracked_text
    assert "BENEFITS_COMPARE_" + "PROVIDER" not in tracked_text
    assert "live_" + "gemini" not in tracked_text
