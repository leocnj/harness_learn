# Agy-Only LLM Call Migration Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the current dual Antigravity/Gemini provider layer with one hardened `agy` LLM call path pinned to the low-tier `gemini-3.7-flash-low` model.

**Architecture:** Preserve the deterministic benefits extraction, alignment, diff, assessment packet, evidence verification, and reporting pipeline. Collapse only the LLM boundary: zero-token `agy` preflight checks validate version, model availability, and privacy configuration; each real packet runs in an isolated temporary directory with JSON Schema, plan mode, sandboxing, disabled slash expansion, and fail-closed envelope validation.

**Tech Stack:** Python 3.12-3.14, Pydantic 2, pytest, Ruff, `subprocess.run(shell=False)`, Antigravity CLI 1.1.12 or newer, installed runtime 1.1.13, model `gemini-3.7-flash-low`.

## Global Constraints

- Use only the official `agy` executable for LLM calls.
- Pin the exact stable model slug `gemini-3.7-flash-low`; reject other model IDs, display labels, Auto routing, Pro models, and higher effort variants.
- Do not keep Gemini CLI as a fallback provider.
- Do not read, copy, log, or request Google credentials.
- Reject API-key, Vertex AI, GCP-project, G1-credit, and paid-overage paths.
- Require `enableTelemetry=false`, `useG1Credits=false`, and `allowNonWorkspaceAccess=false` before document content is sent.
- Invoke `agy` with direct argument vectors and `shell=False`.
- Use `--mode plan`, `--sandbox`, and `--disable-slash-commands` for every model packet.
- Never pass `--continue`, `--conversation`, `--add-dir`, `--agent`, `--new-project`, or `--dangerously-skip-permissions`.
- Preserve `BENEFITS_COMPARE_MAX_PACKET_CHARS=40000`, the existing retry limit, and all recall/evidence/incomplete-run rules.
- Treat Antigravity conversations as retained by Antigravity; do not claim automatic deletion.
- Keep input PDFs unchanged and uncommitted.
- This plan authorizes implementation planning only; execution requires a separate user instruction.

---

## Current-State Delta

The current repository already contains `AntigravityCliRunner`, shared structured-output parsing, and pipeline wiring. The remaining migration work is:

```text
Remove  src/benefits_compare/gemini_cli.py
Remove  src/benefits_compare/resources/gemini-deny-tools.toml
Remove  tests/test_gemini_cli.py
Remove  tests/fixtures/gemini_error.json
Remove  tests/fixtures/gemini_mixed_models.json
Remove  tests/fixtures/gemini_success.json
Modify  src/benefits_compare/settings.py
Modify  src/benefits_compare/contracts.py
Modify  src/benefits_compare/__init__.py
Modify  src/benefits_compare/antigravity_cli.py
Modify  src/benefits_compare/cli.py
Modify  src/benefits_compare/pipeline.py
Modify  src/benefits_compare/report.py
Modify  tests/test_antigravity_cli.py
Modify  tests/test_settings.py
Modify  tests/test_contracts.py
Modify  tests/test_cli.py
Modify  tests/test_pipeline.py
Modify  tests/test_report.py
Modify  tests/test_benchmark.py
Modify  tests/test_skill_contract.py
Modify  pyproject.toml
Modify  README.md
Modify  skills/benefits-booklet-compare/SKILL.md
Modify  benchmarks/old-national-2025-2026/README.md
```

## Stable Interfaces After Migration

| Interface | Contract |
|---|---|
| `HarnessSettings.from_env()` | Returns agy-only settings and rejects prohibited auth/billing configuration. |
| `AntigravityCliRunner.preflight()` | Returns `LlmPreflight` after zero-token version, model, and config checks. |
| `AntigravityCliRunner.run(packet)` | Returns `PacketResult` from one bounded `agy` call. |
| `packet_result_from_payload(...)` | Keeps the existing validated assessment payload contract. |
| `run_comparison(request, runner)` | Keeps the existing pipeline and terminal status behavior. |

---

### Task 1: Collapse Settings and Contracts to Agy Only

**Files:**
- Modify: `src/benefits_compare/settings.py`
- Modify: `src/benefits_compare/contracts.py`
- Modify: `src/benefits_compare/__init__.py`
- Modify: `src/benefits_compare/cli.py`
- Modify: `src/benefits_compare/pipeline.py`
- Test: `tests/test_settings.py`
- Test: `tests/test_contracts.py`
- Test: `tests/test_cli.py`
- Test: `tests/test_pipeline.py`

**Interfaces:**
- Produces `PINNED_LLM_MODEL = "gemini-3.7-flash-low"`.
- Produces `HarnessSettings.agy_executable`, `HarnessSettings.agy_model`, and `HarnessSettings.minimum_agy_version`.
- Renames `GeminiPreflight` to `LlmPreflight` without changing its fields.
- Removes provider selection and Gemini-specific settings.

- [ ] **Step 1: Write failing agy-only settings tests**

```python
def test_defaults_pin_low_tier_agy_model() -> None:
    settings = HarnessSettings.from_env({})
    assert settings.agy_executable == "agy"
    assert settings.agy_model == "gemini-3.7-flash-low"
    assert str(settings.minimum_agy_version) == "1.1.12"


def test_legacy_provider_configuration_is_rejected() -> None:
    with pytest.raises(ConfigurationError, match="BENEFITS_COMPARE_PROVIDER is no longer supported"):
        HarnessSettings.from_env({"BENEFITS_COMPARE_PROVIDER": "gemini-cli"})


def test_model_override_must_equal_pinned_agy_slug() -> None:
    with pytest.raises(ConfigurationError, match="gemini-3.7-flash-low"):
        HarnessSettings.from_env({"BENEFITS_COMPARE_MODEL": "gemini-3.7-flash-high"})
```

- [ ] **Step 2: Run the focused settings tests and verify failure**

Run: `uv run pytest tests/test_settings.py -v`

Expected: FAIL because current settings expose provider, Gemini, and `Gemini 3.5 Flash (High)` fields.

- [ ] **Step 3: Implement exact agy-only settings**

```python
PINNED_LLM_MODEL = "gemini-3.7-flash-low"


@dataclass(frozen=True)
class HarnessSettings:
    agy_executable: str = "agy"
    agy_model: str = PINNED_LLM_MODEL
    minimum_agy_version: Version = field(default_factory=lambda: Version("1.1.12"))
    packet_timeout_seconds: int = 180
    max_packet_attempts: int = 2
    max_packet_chars: int = 40_000
    alignment_threshold: float = 0.72
    ambiguity_margin: float = 0.08
```

Allow only `BENEFITS_COMPARE_AGY_BIN`, `BENEFITS_COMPARE_MODEL`, timeout, attempts, and packet-size overrides. `BENEFITS_COMPARE_MODEL` may be absent or exactly `gemini-3.7-flash-low`. Reject `BENEFITS_COMPARE_PROVIDER`, `BENEFITS_COMPARE_GEMINI_BIN`, and `BENEFITS_COMPARE_AGY_MODEL` so a display label or hidden fallback cannot bypass the pinned slug.

- [ ] **Step 4: Rename the preflight contract**

Rename `GeminiPreflight` to `LlmPreflight` in contracts, exports, pipeline protocol, fake runners, and tests. Preserve exact fields:

```python
class LlmPreflight(FrozenContract):
    complete: bool
    executable: str
    version: str | None
    model: str
    error_code: str | None
    warnings: tuple[str, ...] = ()
    details: JsonMap = Field(default_factory=dict)
```

- [ ] **Step 5: Simplify CLI runner construction**

Replace provider branching with:

```python
def build_runner(settings: HarnessSettings) -> AntigravityCliRunner:
    return AntigravityCliRunner(settings)
```

Require CLI `--model` to equal `gemini-3.7-flash-low`.

- [ ] **Step 6: Run contract, settings, CLI, and pipeline tests**

Run: `uv run pytest tests/test_contracts.py tests/test_settings.py tests/test_cli.py tests/test_pipeline.py -v`

Expected: PASS with no provider-selection cases remaining.

- [ ] **Step 7: Commit the agy-only contract**

```bash
git add src/benefits_compare/settings.py src/benefits_compare/contracts.py src/benefits_compare/__init__.py src/benefits_compare/cli.py src/benefits_compare/pipeline.py tests/test_settings.py tests/test_contracts.py tests/test_cli.py tests/test_pipeline.py
git commit -m "refactor: make Antigravity the only LLM runner"
```

---

### Task 2: Replace Model Probe with Zero-Token Agy Preflight

**Files:**
- Modify: `src/benefits_compare/antigravity_cli.py`
- Test: `tests/test_antigravity_cli.py`

**Interfaces:**
- `preflight() -> LlmPreflight` runs exactly three read-only CLI commands.
- `LlmPreflight.details` records normalized model and config checks.

- [ ] **Step 1: Add machine-readable model and config fixtures**

Use these minimal envelopes in test helpers:

```python
MODELS_ENVELOPE = {
    "conversation_id": "",
    "status": "SUCCESS",
    "usage": {"total_tokens": 0},
    "command": {
        "name": "models",
        "data": {"models": [
            {"id": "gemini-3.7-flash-low", "label": "Gemini 3.7 Flash (Low)"}
        ]},
    },
}

CONFIG_ENVELOPE = {
    "conversation_id": "",
    "status": "SUCCESS",
    "usage": {"total_tokens": 0},
    "command": {"name": "config", "data": {"config": {
        "enableTelemetry": False,
        "useG1Credits": False,
        "allowNonWorkspaceAccess": False,
    }}},
}
```

- [ ] **Step 2: Write failing exact-command tests**

```python
def test_preflight_uses_zero_token_commands(prepared_runner, process) -> None:
    result = prepared_runner.preflight()
    assert result.complete is True
    assert process.calls[0].argv == ["/usr/local/bin/agy", "--version"]
    assert process.calls[1].argv == ["/usr/local/bin/agy", "--output-format", "json", "models"]
    assert process.calls[2].argv == [
        "/usr/local/bin/agy", "--output-format", "json",
        "--print-timeout", "30s", "-p", "/config",
    ]
    assert all(call.result_usage_total_tokens == 0 for call in process.calls[1:])
```

- [ ] **Step 3: Run the preflight tests and verify failure**

Run: `uv run pytest tests/test_antigravity_cli.py -k preflight -v`

Expected: FAIL because current preflight sends a model prompt instead of inspecting `models` and `/config`.

- [ ] **Step 4: Implement version and model checks**

Require `agy >=1.1.12`. Parse model IDs only from `command.name == "models"` and `command.data.models`. Fail with `agy_model_unavailable` unless `gemini-3.7-flash-low` exists. Reject nonzero token usage or nonempty conversation IDs with `agy_preflight_not_zero_token`.

- [ ] **Step 5: Implement privacy and billing config checks**

Parse only `command.name == "config"`. Fail closed with these codes:

```python
REQUIRED_CONFIG = {
    "enableTelemetry": (False, "agy_telemetry_enabled"),
    "useG1Credits": (False, "agy_g1_credits_enabled"),
    "allowNonWorkspaceAccess": (False, "agy_nonworkspace_access_enabled"),
}
```

Missing values fail as `agy_config_unverifiable`. Record the three verified values in `LlmPreflight.details`, not the entire user configuration.

- [ ] **Step 6: Add malformed and policy-failure tests**

Cover missing `command`, wrong command name, absent model, telemetry enabled, credits enabled, outside access enabled, nonzero token usage, nonempty conversation ID, timeout, and authentication failure.

- [ ] **Step 7: Run and commit the zero-token preflight**

Run: `uv run pytest tests/test_antigravity_cli.py -k preflight -v`

Expected: PASS.

```bash
git add src/benefits_compare/antigravity_cli.py tests/test_antigravity_cli.py
git commit -m "feat: verify Antigravity model and privacy settings"
```

---

### Task 3: Harden the Agy Packet Argument Vector

**Files:**
- Modify: `src/benefits_compare/antigravity_cli.py`
- Test: `tests/test_antigravity_cli.py`

**Interfaces:**
- `run(packet: AssessmentPacket) -> PacketResult` remains unchanged.
- `_build_argv(...)` uses a schema path, temporary log path, and the pinned model slug.

- [ ] **Step 1: Write the failing exact-argv test**

```python
def test_packet_call_is_sandboxed_and_does_not_resume_prior_conversation(prepared_runner, process) -> None:
    result = prepared_runner.run(packet())
    assert result.complete is True
    call = process.packet_call
    argv = call.argv
    assert argv[:3] == ["/usr/local/bin/agy", "--output-format", "json"]
    assert argv_slice(argv, "--model", 2) == ["--model", "gemini-3.7-flash-low"]
    assert argv_slice(argv, "--mode", 2) == ["--mode", "plan"]
    assert "--sandbox" in argv
    assert "--disable-slash-commands" in argv
    assert "--json-schema" in argv
    assert Path(argv[argv.index("--json-schema") + 1]).name == "assessment.schema.json"
    assert Path(argv[argv.index("--log-file") + 1]).name == "agy.log"
    assert not {
        "--continue", "--conversation", "--add-dir", "--agent", "--new-project",
        "--dangerously-skip-permissions",
    }.intersection(argv)
    assert call.kwargs["shell"] is False
```

- [ ] **Step 2: Run the packet argv test and verify failure**

Run: `uv run pytest tests/test_antigravity_cli.py -k packet_call_is_sandboxed_and_does_not_resume -v`

Expected: FAIL because current code uses a display label, embeds the schema in argv, and does not disable slash commands or route its log.

- [ ] **Step 3: Create secure temporary packet files**

Use `tempfile.TemporaryDirectory(prefix="benefits-compare-agy-")`, `chmod(0o700)` on the directory, and `chmod(0o600)` on `assessment.schema.json`. Write the existing response schema with compact JSON. The directory must contain no PDF, extracted evidence file, credential, skill, plugin, or source-tree symlink.

- [ ] **Step 4: Build the exact direct argument vector**

```python
argv = [
    executable,
    "--output-format", "json",
    "--print-timeout", f"{settings.packet_timeout_seconds}s",
    "--model", "gemini-3.7-flash-low",
    "--mode", "plan",
    "--sandbox",
    "--disable-slash-commands",
    "--log-file", str(log_path),
    "--json-schema", str(schema_path),
    "--print", packet_prompt,
]
```

Call `subprocess.run` with `shell=False`, `cwd=temp_dir`, `capture_output=True`, `text=True`, the existing timeout, and the sanitized environment. Do not pass packet content on standard input because current print mode uses the prompt flag.

- [ ] **Step 5: Delete temporary log and schema through context cleanup**

Assert both paths cease to exist after success, timeout, malformed output, and `KeyboardInterrupt` cleanup. Do not copy the log into run artifacts. Error messages may contain stable error codes and exit status only, never stdout, stderr, or prompt content.

- [ ] **Step 6: Validate the Antigravity envelope**

Require `status == "SUCCESS"`, a nonempty `conversation_id`, an object `structured_output`, `num_turns >= 1`, and a usage object. Pass `structured_output` to `packet_result_from_payload`; do not parse free-form `response` as a fallback.

- [ ] **Step 7: Add process-argument privacy documentation test**

Assert README contains the exact phrase `packet excerpts are temporarily present in the agy process argument list` so same-user process visibility is not hidden.

- [ ] **Step 8: Run and commit packet hardening**

Run: `uv run pytest tests/test_antigravity_cli.py tests/test_skill_contract.py -v`

Expected: PASS.

```bash
git add src/benefits_compare/antigravity_cli.py tests/test_antigravity_cli.py tests/test_skill_contract.py README.md
git commit -m "feat: harden Antigravity packet execution"
```

---

### Task 4: Record Antigravity Conversation Retention Truthfully

**Files:**
- Modify: `src/benefits_compare/contracts.py`
- Modify: `src/benefits_compare/pipeline.py`
- Modify: `src/benefits_compare/report.py`
- Test: `tests/test_contracts.py`
- Test: `tests/test_pipeline.py`
- Test: `tests/test_report.py`

**Interfaces:**
- `PacketResult.session_id` continues to hold the returned Antigravity conversation ID.
- `run.json` adds `llm.retention_mode` and `llm.conversation_ids`.
- Approved-internal runs with retained conversations become `complete_with_warnings` if otherwise complete.

- [ ] **Step 1: Write failing retention metadata tests**

```python
def test_public_run_records_antigravity_managed_retention() -> None:
    result = complete_pipeline_result(classification="public", session_ids=("conv-1", "conv-2"))
    payload = build_run_payload(result)
    assert payload["llm"]["retention_mode"] == "antigravity-managed"
    assert payload["llm"]["conversation_ids"] == ["conv-1", "conv-2"]
    assert result.run_status is RunStatus.COMPLETE


def test_internal_run_with_retained_conversation_warns() -> None:
    result = complete_pipeline_result(classification="approved-internal", session_ids=("conv-1",))
    assert result.run_status is RunStatus.COMPLETE_WITH_WARNINGS
    assert "agy_conversation_retained" in result.warnings
```

- [ ] **Step 2: Run retention tests and verify failure**

Run: `uv run pytest tests/test_pipeline.py tests/test_report.py -k retention -v`

Expected: FAIL because current metadata calls conversations sessions and does not expose retention mode.

- [ ] **Step 3: Add normalized LLM metadata**

Collect unique nonempty `PacketResult.session_id` values in packet order. Store only IDs, never transcripts. Use provider name `antigravity-cli`, exact model slug, CLI version, config preflight results, and `retention_mode: antigravity-managed`.

- [ ] **Step 4: Apply classification-aware terminal status**

Public runs retain their evidence-derived status and include informational retention metadata. Otherwise-complete approved-internal runs become `complete_with_warnings`. Already-incomplete runs remain incomplete. Broker reports explain that the harness never resumes or deletes the recorded conversations because no documented headless delete command exists.

- [ ] **Step 5: Remove false cleanup language**

Delete assertions and documentation claiming Antigravity calls are stateless or conversation-free. Keep tests asserting that no Gemini `--delete-session` command is attempted.

- [ ] **Step 6: Run and commit retention reporting**

Run: `uv run pytest tests/test_contracts.py tests/test_pipeline.py tests/test_report.py -v`

Expected: PASS.

```bash
git add src/benefits_compare/contracts.py src/benefits_compare/pipeline.py src/benefits_compare/report.py tests/test_contracts.py tests/test_pipeline.py tests/test_report.py
git commit -m "feat: report Antigravity conversation retention"
```

---

### Task 5: Remove Legacy Gemini CLI Code and Rename Live Tests

**Files:**
- Delete: `src/benefits_compare/gemini_cli.py`
- Delete: `src/benefits_compare/resources/gemini-deny-tools.toml`
- Delete: `tests/test_gemini_cli.py`
- Delete: `tests/fixtures/gemini_error.json`
- Delete: `tests/fixtures/gemini_mixed_models.json`
- Delete: `tests/fixtures/gemini_success.json`
- Modify: `src/benefits_compare/antigravity_cli.py`
- Modify: `tests/test_benchmark.py`
- Modify: `pyproject.toml`

**Interfaces:**
- Moves shared sanitization/version/process helpers required by agy into `antigravity_cli.py` or a provider-neutral `llm_process.py` only when two or more agy modules consume them.
- Replaces marker `live_gemini` with `live_agy`.

- [ ] **Step 1: Write the failing no-legacy import test**

```python
def test_no_legacy_gemini_provider_files_remain() -> None:
    assert not Path("src/benefits_compare/gemini_cli.py").exists()
    assert not Path("tests/test_gemini_cli.py").exists()
    assert not list(Path("tests/fixtures").glob("gemini_*.json"))
```

- [ ] **Step 2: Run the no-legacy test and verify failure**

Run: `uv run pytest tests/test_skill_contract.py -k no_legacy -v`

Expected: FAIL while legacy files remain.

- [ ] **Step 3: Move only agy-required helpers before deleting files**

Move prohibited-auth-variable detection, sanitized environment construction, semantic version parsing, stable process failure mapping, and packet failure construction. Rename Gemini-specific helper names to LLM-neutral names. Do not carry Gemini envelope parsing or session deletion.

- [ ] **Step 4: Delete legacy implementation and fixtures**

Delete the six listed legacy files. Remove provider branches, Gemini executable/version settings, Gemini metadata compatibility fields, and all imports.

- [ ] **Step 5: Rename live markers and benchmark runner**

In `pyproject.toml`:

```toml
addopts = "-ra --strict-markers -m 'not live_agy'"
markers = [
  "live_agy: opt-in test that invokes the installed Antigravity CLI",
]
```

Change the live benchmark to construct only `AntigravityCliRunner` and require the pinned agy slug.

- [ ] **Step 6: Run import and offline suites**

Run: `uv run pytest -m "not live_agy" -v`

Expected: PASS with no Gemini CLI import, command, fixture, or marker.

- [ ] **Step 7: Commit legacy removal**

```bash
git add -u
git add src/benefits_compare/antigravity_cli.py tests/test_benchmark.py pyproject.toml tests/test_skill_contract.py
git commit -m "refactor: remove legacy Gemini CLI provider"
```

---

### Task 6: Update Operator Skill and Documentation

**Files:**
- Modify: `README.md`
- Modify: `skills/benefits-booklet-compare/SKILL.md`
- Modify: `benchmarks/old-national-2025-2026/README.md`
- Test: `tests/test_skill_contract.py`

**Interfaces:**
- Documents one supported LLM path: `agy` plus `gemini-3.7-flash-low`.
- Preserves classification, evidence, and broker-confirmation rules.

- [ ] **Step 1: Write failing documentation contract tests**

```python
def test_operator_docs_are_agy_only() -> None:
    text = Path("README.md").read_text() + Path("skills/benefits-booklet-compare/SKILL.md").read_text()
    assert "agy --version" in text
    assert "agy --output-format json models" in text
    assert "gemini-3.7-flash-low" in text
    assert "Gemini CLI" not in text
    assert "BENEFITS_COMPARE_PROVIDER" not in text
    assert "packet excerpts are temporarily present in the agy process argument list" in text
```

- [ ] **Step 2: Run documentation tests and verify failure**

Run: `uv run pytest tests/test_skill_contract.py -v`

Expected: FAIL because current docs retain Gemini CLI fallback and 3.5 High instructions.

- [ ] **Step 3: Update setup and preflight documentation**

Document:

```bash
agy --version
agy --output-format json models
agy --output-format json --print-timeout 30s -p "/config"
```

Require version 1.1.12+, model ID `gemini-3.7-flash-low`, telemetry false, G1 credits false, and outside-workspace access false.

- [ ] **Step 4: Update the comparison command**

```bash
uv run benefits-compare \
  --old data/old-national-2025-new-hire-benefits-guide.pdf \
  --new data/old-national-2026-new-hire-benefits-guide.pdf \
  --output /private/tmp/benefits-booklet-review \
  --data-classification public \
  --model gemini-3.7-flash-low
```

- [ ] **Step 5: Document retention and process-list limitations**

State that Antigravity manages conversation retention, conversation IDs appear in `run.json`, the harness never resumes them, approved-internal runs warn, and packet excerpts are temporarily present in the agy process argument list. Reiterate that personal-device and personal-account use requires employer approval for nonpublic employer documents.

- [ ] **Step 6: Run and commit docs**

Run: `uv run pytest tests/test_skill_contract.py -v`

Expected: PASS.

```bash
git add README.md skills/benefits-booklet-compare/SKILL.md benchmarks/old-national-2025-2026/README.md tests/test_skill_contract.py
git commit -m "docs: document agy-only benefits assessment"
```

---

### Task 7: Offline and Live Acceptance Gates

**Files:**
- Modify only tracked files that fail the checks below.
- Runtime output: `/private/tmp/benefits-booklet-agy-acceptance/`

**Interfaces:**
- Offline verification performs no network or `agy` execution.
- Live preflight uses zero tokens and no conversation.
- Live comparison uses only approved sample inputs.

- [ ] **Step 1: Run formatting, lint, and offline tests**

```bash
uv run ruff format --check .
uv run ruff check .
uv run pytest -m "not live_agy" -v
git diff --check
```

Expected: all commands PASS.

- [ ] **Step 2: Run zero-token live preflight**

Run: `uv run pytest -m live_agy tests/test_antigravity_cli.py -k live_preflight -v`

Expected: version 1.1.12+, model available, required config false, zero tokens, empty conversation ID.

- [ ] **Step 3: Run a generated-public-PDF smoke comparison**

Use the test fixture builder to create two synthetic public PDFs under `/private/tmp/benefits-booklet-agy-synthetic/`, then run the CLI with `gemini-3.7-flash-low`. Expected: either a verified complete result or an explicit incomplete result; never a false clean result.

- [ ] **Step 4: Run the sample-booklet comparison**

```bash
uv run benefits-compare \
  --old data/old-national-2025-new-hire-benefits-guide.pdf \
  --new data/old-national-2026-new-hire-benefits-guide.pdf \
  --output /private/tmp/benefits-booklet-agy-acceptance \
  --data-classification public \
  --model gemini-3.7-flash-low
```

- [ ] **Step 5: Inspect artifacts in evidence-first order**

Read `run.json`, then `findings.json`, `broker-review.md`, and `evidence/`. Confirm model slug, CLI version, zero-token preflight, config values, conversation IDs, retention mode, packet coverage, source citations, and absence of credentials, full prompts, source PDFs, or agy logs.

- [ ] **Step 6: Re-run recall acceptance**

Run: `uv run pytest -m live_agy tests/test_benchmark.py -v`

Expected: 100% Critical/High recall, at least 95% Medium recall, zero unsupported Critical/High report claims, or an explicit incomplete status if a required packet fails.

- [ ] **Step 7: Verify repository scope**

Run: `git status --short && git diff --check && git log --oneline --decorate -12`

Expected: no input PDFs or runtime artifacts tracked; focused commits for Tasks 1-6.

- [ ] **Step 8: Commit only corrections found by acceptance**

If tracked-file corrections were required:

```bash
git add -u
git commit -m "test: satisfy agy-only acceptance gate"
```

If no corrections were required, do not create an empty commit.
