# Antigravity CLI Provider Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the retired consumer Gemini CLI authentication path with a bounded Antigravity CLI provider while preserving the existing benefits comparison contracts.

**Architecture:** Keep `GeminiCliRunner` as the legacy provider and add `AntigravityCliRunner` behind an explicit provider selection in `HarnessSettings`. The Antigravity runner will call `agy --print` in JSON mode with the packet's response schema, normalize its envelope into the existing `PacketResult` path, and avoid conversation continuation because headless runs are stateless by default.

**Tech Stack:** Python 3.12+, Pydantic 2, pytest, Ruff, `subprocess.run`, installed Antigravity CLI 1.1.4, Gemini 3.5 Flash (High).

## Global Constraints

- Keep the public logical model identifier exactly `gemini-3.5-flash`.
- Use the installed Antigravity model label `Gemini 3.5 Flash (High)` by default.
- Invoke CLIs with direct argument vectors and `shell=False`.
- Send only bounded assessment packets; preserve `BENEFITS_COMPARE_MAX_PACKET_CHARS=40000` as the default.
- Use Antigravity `--mode plan`; do not pass `--continue`, `--conversation`, or `--dangerously-skip-permissions`.
- Do not read, copy, log, or request OAuth credentials.
- Do not add API-key, Vertex, or paid-overage fallback paths.
- Preserve fail-closed behavior for authentication, timeout, malformed output, model mismatch, and incomplete packet coverage.
- Keep the two input PDFs uncommitted.

---

### Task 1: Add provider and Antigravity settings

**Files:**
- Modify: `src/benefits_compare/settings.py`
- Test: `tests/test_settings.py`
- Modify: `src/benefits_compare/pipeline.py:715-730`
- Test: `tests/test_pipeline.py`
- Modify: `README.md:7-30`

**Interfaces:**
- Produces `HarnessSettings.provider: str`, `HarnessSettings.antigravity_executable: str`, and `HarnessSettings.antigravity_model: str`.
- Accepts `BENEFITS_COMPARE_PROVIDER` values `antigravity` and `gemini-cli`, defaulting to `antigravity`.
- Accepts `BENEFITS_COMPARE_AGY_BIN`, defaulting to `agy`.
- Accepts `BENEFITS_COMPARE_AGY_MODEL`, defaulting to `Gemini 3.5 Flash (High)`.
- Keeps `BENEFITS_COMPARE_MODEL=gemini-3.5-flash` validation unchanged.

- [ ] **Step 1: Write failing settings tests**

Add tests that assert default Antigravity settings, explicit legacy provider selection, custom Antigravity executable/model values, and rejection of unknown providers.

```python
def test_defaults_use_antigravity() -> None:
    settings = HarnessSettings.from_env({})

    assert settings.provider == "antigravity"
    assert settings.antigravity_executable == "agy"
    assert settings.antigravity_model == "Gemini 3.5 Flash (High)"


def test_rejects_unknown_provider() -> None:
    with pytest.raises(ConfigurationError, match="BENEFITS_COMPARE_PROVIDER"):
        HarnessSettings.from_env({"BENEFITS_COMPARE_PROVIDER": "unknown"})
```

- [ ] **Step 2: Run the settings tests and verify the expected failure**

Run: `.venv/bin/pytest tests/test_settings.py -q`  
Expected: FAIL because the new settings fields and provider validation do not exist.

- [ ] **Step 3: Implement the bounded settings fields**

Add constants for the provider values and default Antigravity model. Parse and validate the three new environment variables without changing the prohibited-auth-variable check or logical model check.

- [ ] **Step 4: Run settings and metadata tests**

Run: `.venv/bin/pytest tests/test_settings.py tests/test_pipeline.py -q`  
Expected: PASS.

- [ ] **Step 5: Update documentation and commit the settings slice**

Document Antigravity sign-in, provider/model environment overrides, and the unchanged logical `--model gemini-3.5-flash` contract in `README.md`. Commit only the settings, metadata, tests, and README changes:

```bash
git add src/benefits_compare/settings.py src/benefits_compare/pipeline.py tests/test_settings.py tests/test_pipeline.py README.md
git commit -m "feat: configure Antigravity provider"
```

### Task 2: Extract shared assessment payload validation

**Files:**
- Create: `src/benefits_compare/assessment_result.py`
- Modify: `src/benefits_compare/gemini_cli.py:300-540`
- Test: `tests/test_assessment_result.py`
- Modify: `tests/test_gemini_cli.py`

**Interfaces:**
- Produces `packet_result_from_payload(payload, packet, session_id, warnings, stats) -> PacketResult`.
- The helper validates `packet_id`, `findings`, Pydantic finding fields, schema diagnostics, and preserves stats without exposing raw prompts.
- Legacy Gemini parsing delegates to this helper; behavior and error codes remain unchanged.

- [ ] **Step 1: Write failing shared-parser tests**

Cover a valid payload, packet ID mismatch, missing findings list, invalid finding schema, and preservation of `stats`/warnings.

```python
def test_packet_result_from_payload_validates_findings() -> None:
    result = packet_result_from_payload(
        {"packet_id": "p1", "findings": []},
        packet("p1"),
        session_id="conversation-1",
        warnings=("agy_warning",),
        stats={"usage": {"total_tokens": 3}},
    )

    assert result.complete is True
    assert result.session_id == "conversation-1"
    assert result.warnings == ("agy_warning",)
    assert result.stats["usage"]["total_tokens"] == 3
```

- [ ] **Step 2: Run the parser tests and verify the expected failure**

Run: `.venv/bin/pytest tests/test_assessment_result.py -q`  
Expected: FAIL because the module/function does not exist.

- [ ] **Step 3: Move the existing inner-payload validation into the shared helper**

Preserve the current error codes (`malformed_inner_json`, `malformed_inner_schema`, `packet_id_mismatch`) and diagnostics shape. Change `GeminiCliRunner` only enough to call the helper after decoding its `response` string.

- [ ] **Step 4: Run both parser and Gemini runner tests**

Run: `.venv/bin/pytest tests/test_assessment_result.py tests/test_gemini_cli.py -q`  
Expected: PASS with the existing 18 Gemini CLI tests still green.

- [ ] **Step 5: Commit the shared parser slice**

```bash
git add src/benefits_compare/assessment_result.py src/benefits_compare/gemini_cli.py tests/test_assessment_result.py tests/test_gemini_cli.py
git commit -m "refactor: share assessment payload validation"
```

### Task 3: Implement the Antigravity CLI runner

**Files:**
- Create: `src/benefits_compare/antigravity_cli.py`
- Create: `tests/test_antigravity_cli.py`
- Modify: `src/benefits_compare/settings.py` only if a version-floor constant is needed

**Interfaces:**
- `AntigravityCliRunner(settings, run_process=None, which=None, environ=None)` matches the injected-process pattern used by `GeminiCliRunner`.
- `preflight() -> GeminiPreflight` runs `agy --version` and a no-document structured JSON probe.
- `run(packet: AssessmentPacket) -> PacketResult` sends one packet and returns the shared validated result.

- [ ] **Step 1: Write failing Antigravity argv and envelope tests**

Create fake process helpers that return `1.1.4` for `--version` and an Antigravity JSON envelope for packet calls. Assert the exact command shape:

```python
assert call.argv[:3] == ["/usr/local/bin/agy", "--print", expected_prompt]
assert argv_slice(call.argv, "--output-format", 2) == ["--output-format", "json"]
assert argv_slice(call.argv, "--mode", 2) == ["--mode", "plan"]
assert argv_slice(call.argv, "--model", 2) == ["--model", "Gemini 3.5 Flash (High)"]
assert "--json-schema" in call.argv
assert "--continue" not in call.argv
assert "--conversation" not in call.argv
assert call.kwargs["shell"] is False
```

- [ ] **Step 2: Run the Antigravity tests and verify the expected failure**

Run: `.venv/bin/pytest tests/test_antigravity_cli.py -q`  
Expected: FAIL because the runner module does not exist.

- [ ] **Step 3: Implement version and executable preflight**

Resolve `settings.antigravity_executable` with `shutil.which`, parse the CLI version from stdout, require `>=1.1.4`, and return the existing stable preflight error codes for missing, invalid, unsupported, or failed executables.

- [ ] **Step 4: Implement structured Antigravity probe parsing**

Run a prompt that asks for an empty JSON object with `--output-format json` and `--json-schema '{"type":"object"}'`. Require `status == "SUCCESS"`, a string `conversation_id`, and an object `structured_output`. Record the CLI version, logical model, Antigravity model, and usage metadata without retaining the prompt.

- [ ] **Step 5: Implement one-packet execution**

Build the prompt from the existing packet prompt plus `packet.model_dump_json()`. Pass the packet's `response_schema` to `--json-schema`. Normalize `structured_output` into `packet_result_from_payload`, use `conversation_id` as `session_id`, and return `agy_authentication_failed`, `agy_status_error`, `agy_malformed_envelope`, or `packet_timeout` as appropriate.

- [ ] **Step 6: Verify no cleanup subprocess is attempted**

Add an assertion that a successful run makes exactly one packet process call after preflight and never invokes `--delete-session`. This is intentional because Antigravity headless runs do not use conversation continuation and do not expose the Gemini cleanup command.

- [ ] **Step 7: Run focused tests and commit the runner**

Run: `.venv/bin/pytest tests/test_antigravity_cli.py tests/test_assessment_result.py tests/test_gemini_cli.py -q`  
Expected: PASS.

```bash
git add src/benefits_compare/antigravity_cli.py tests/test_antigravity_cli.py
git commit -m "feat: add Antigravity CLI assessment runner"
```

### Task 4: Wire provider selection into the CLI and reports

**Files:**
- Modify: `src/benefits_compare/cli.py:1-50`
- Test: `tests/test_cli.py`
- Modify: `src/benefits_compare/pipeline.py:715-730`
- Test: `tests/test_pipeline.py`
- Modify: `src/benefits_compare/report.py` only if model-stat labels need provider context
- Test: `tests/test_report.py` only if report metadata changes

**Interfaces:**
- `build_runner(settings: HarnessSettings) -> GeminiCliRunner | AntigravityCliRunner` selects the configured provider.
- Default CLI invocation uses `AntigravityCliRunner`.
- Explicit `BENEFITS_COMPARE_PROVIDER=gemini-cli` retains legacy behavior.

- [ ] **Step 1: Write failing provider-selection tests**

Assert default selection returns an Antigravity runner, explicit `gemini-cli` returns the existing runner, and the CLI continues rejecting a non-logical model identifier.

- [ ] **Step 2: Run the provider-selection tests and verify failure**

Run: `.venv/bin/pytest tests/test_cli.py tests/test_pipeline.py -q`  
Expected: FAIL because no runner factory exists and the CLI always constructs `GeminiCliRunner`.

- [ ] **Step 3: Add the runner factory and wire it into `main()`**

Construct the selected runner after `HarnessSettings.from_env()`. Do not broaden exception handling or alter exit-code semantics.

- [ ] **Step 4: Add provider/model metadata to `run.json`**

Record `provider`, executable, logical model, provider model, version floor, timeout, attempts, packet limit, and overage setting. Keep existing `gemini_model` metadata for compatibility with report consumers.

- [ ] **Step 5: Run CLI, pipeline, and report tests**

Run: `.venv/bin/pytest tests/test_cli.py tests/test_pipeline.py tests/test_report.py -q`  
Expected: PASS.

- [ ] **Step 6: Commit the wiring slice**

```bash
git add src/benefits_compare/cli.py src/benefits_compare/pipeline.py src/benefits_compare/report.py tests/test_cli.py tests/test_pipeline.py tests/test_report.py
git commit -m "feat: select Antigravity assessment provider"
```

### Task 5: Full verification and live PDF review

**Files:**
- Modify: `README.md` if command examples or live-run notes need correction
- Test: `tests/test_gemini_cli.py`, `tests/test_antigravity_cli.py`, and full suite
- Runtime artifacts: `/private/tmp/harness_learn-benefits-agy-review/`

**Interfaces:**
- Uses the completed CLI command with `BENEFITS_COMPARE_PROVIDER=antigravity` and the existing two PDFs.
- Produces `findings.json`, `broker-review.md`, `run.json`, and `evidence/` only if artifact writing succeeds.

- [ ] **Step 1: Run formatting, lint, and offline tests**

Run:

```bash
.venv/bin/ruff format --check .
.venv/bin/ruff check .
.venv/bin/pytest -m 'not live_gemini' -q
git diff --check
```

Expected: formatting/lint pass; offline suite passes with only the known benchmark-PDF skip.

- [ ] **Step 2: Run the real Antigravity preflight on the two PDFs**

Use `BENEFITS_COMPARE_MAX_PACKET_CHARS=1000` first so only the no-document probe runs and the provider/auth/output boundary is verified. Inspect the recovery snapshot for `status`, `error_code`, and warnings.

- [ ] **Step 3: Run the real bounded comparison**

Run with the default 40,000-character packet limit:

```bash
BENEFITS_COMPARE_PROVIDER=antigravity \
.venv/bin/benefits-compare \
  --old data-old-national-2025-new-hire-benefits-guide.pdf \
  --new data-old-national-2026-new-hire-benefits-guide.pdf \
  --output /private/tmp/harness_learn-benefits-agy-review \
  --data-classification public \
  --model gemini-3.5-flash
```

- [ ] **Step 4: Inspect live artifacts and coverage**

Read `run.json` first, then `findings.json` and `broker-review.md`. Confirm provider/model/version metadata, packet failures, skipped packets, session diagnostics, evidence citations, and that no credentials or full prompts are present.

- [ ] **Step 5: Commit final documentation/test adjustments**

```bash
git add README.md src tests
git commit -m "test: verify Antigravity benefits review"
```

