# OpenRouter LLM Checks, Compact PDF Fixtures, and Trustworthy Recall Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:subagent-driven-development` (recommended) or `superpowers:executing-plans` to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. This plan is intended for `luna_worker`; the current Terra pass is specification and planning only.

**Goal:** Replace the unusable Agy/Gemini call path with a bounded OpenRouter semantic-review adapter, add committed three-page development PDFs with real material changes, and make the benchmark recall result an auditable, fail-closed measurement.

**Architecture:** Deterministic PDF extraction, alignment, diffing, and verification remain authoritative. `OpenRouterRunner` sends only already-bounded assessment-packet JSON to the OpenRouter OpenAI-compatible chat-completions endpoint and converts only schema-valid responses into existing `PacketResult` objects. The benchmark scorer moves from a test-local helper to a production-neutral evaluator that reports denominators, misses, invalid input gates, rejected claims, and negative-control violations without emitting a recall number when coverage is incomplete.

**Tech Stack:** Python 3.12–3.14, standard-library `urllib.request`, `python-dotenv`, Pydantic 2, `pypdf`, pytest, Ruff, OpenRouter chat completions API, locally supplied `.env` configuration.

## Global Constraints

- Implement on one in-repo branch only: `feature/openrouter-dev-fixtures-recall-eval`; do not create a Git worktree.
- Before creating the branch, inspect `git status --short --branch`; preserve the existing unrelated untracked `docs/benefits-packet-preprocessing-explainer.md` and never stage it.
- This plan supersedes the Agy-only runner plan for runtime LLM calls. Remove executable Agy and legacy Gemini CLI provider paths; do not retain a silent fallback.
- The user will later place both `OPENROUTER_API_KEY` and `BENEFITS_COMPARE_OPENROUTER_MODEL` in the repository-root `.env`. There is no default model and no model discovery/routing/auto-selection.
- Add `.env` to `.gitignore` and commit `.env.example` with only the two variable names and explanatory comments. Never read, print, stage, commit, or request the actual key.
- Load `.env` once at the CLI boundary with `load_dotenv(override=False)` before constructing `HarnessSettings`; library modules and tests receive explicit environment mappings and never load a dotenv file implicitly.
- Send only `AssessmentPacket` JSON plus the fixed assessment instruction and JSON schema. Never send source PDF files, filesystem paths, credentials, run directories, or complete document text.
- Use HTTPS, an explicit 180-second request timeout, no retries for content-generating requests, and no extra dependencies for HTTP.
- Offline tests must monkeypatch the HTTP transport and make no network request. A live test is opt-in and remains skipped until the user has supplied both local environment values.
- Keep the existing `complete`, `complete_with_warnings`, and `incomplete` semantics. A failed, skipped, rejected, or unverifiable packet makes coverage incomplete and cannot be counted as an absence or as negative evidence.
- Create and commit `tests/fixtures/mock_old.pdf` and `tests/fixtures/mock_new.pdf`, each exactly three pages. They are developer fixtures copied from approved local sample inputs, not new source documents.
- Preserve original source-PDF page provenance in `tests/fixtures/mock_benefits_pages.json`; fixture page 1–3 are not the original PDF page numbers.
- Recall is reportable only for a complete `PipelineResult` whose verification is complete, whose input fixture identity matches the benchmark manifest, and whose gold set is SME-reviewed. Otherwise return a gate-failed result with no recall values.
- Until an insurance SME approves the anchor set, label every metric `provisional_machine_assisted`; tests may exercise it but it is not a business-quality claim.

---

## Locked Fixture Content

| Fixture page | `mock_old.pdf` source page | `mock_new.pdf` source page | Required material differences |
| --- | ---: | ---: | --- |
| 1 | 4 | 4 | Healthcare FSA `$3,300` → `$3,400`; dependent-care FSA `$5,000` → `$7,500`; carryover `$660` → `$680`; parking/transit `$325` → `$340`; VytlOne network and no-cost maintenance-medication language newly present in the compact new fixture |
| 2 | 18 | 20 | 2025 → 2026 medical premiums, including employee-only PPO `< $50K` `$235` → `$238` and `>= $50K` `$257` → `$262` |
| 3 | 19 | 21 | HSA employee contribution limits `$3,800/$7,550` → `$3,900/$7,750`; company contribution stays `$500/$1,000` as a non-change control |

The fixture benchmark must contain only anchors observable in these six pages. It must not reuse full-booklet page numbers as fixture page numbers.

## File Structure

| Path | Responsibility |
| --- | --- |
| `src/benefits_compare/openrouter.py` | Bounded OpenRouter HTTP request, authentication-safe preflight, response parsing, and error mapping. |
| `src/benefits_compare/settings.py` | OpenRouter-only configuration validation; no provider routing or default model. |
| `src/benefits_compare/contracts.py` | Rename `GeminiPreflight` to provider-neutral `LlmPreflight`; preserve packet/finding contracts. |
| `src/benefits_compare/cli.py` | Build the OpenRouter runner and require CLI model/config consistency. |
| `.env.example`, `.gitignore` | Safe local configuration template and explicit exclusion of the real repository-root `.env`. |
| `src/benefits_compare/pipeline.py` | Record provider-neutral version/config metadata and retain fail-closed terminal statuses. |
| `src/benefits_compare/evaluation.py` | Deterministic benchmark loading, manifest validation, one-to-one anchor matching, and structured recall metrics. |
| `src/benefits_compare/gemini_cli.py` | Delete. |
| `src/benefits_compare/antigravity_cli.py` | Delete. |
| `src/benefits_compare/assess.py` | Update runner protocol wording only if it names Gemini. |
| `tests/fixtures/build_mock_benefit_pdfs.py` | Reproducibly copy the six locked source pages with `pypdf`; never fabricate benefit content. |
| `tests/fixtures/mock_old.pdf`, `tests/fixtures/mock_new.pdf` | The committed three-page development PDFs. |
| `tests/fixtures/mock_benefits_pages.json` | Fixture/source identity, original page mapping, SHA-256 values, and expected page count. |
| `benchmarks/mock-old-national-2025-2026/gold.json` | SME-review-gated anchor set for the compact fixtures. |
| `benchmarks/mock-old-national-2025-2026/README.md` | Exact fixture scope and honest benchmark interpretation. |
| `tests/test_openrouter.py` | Offline request-shape, safety, response, and failure tests. |
| `tests/test_mock_fixtures.py` | Fixture page count, source mapping, hashes, and required text checks. |
| `tests/test_evaluation.py` | Evaluator unit tests and fail-closed recall gates. |
| Existing runner/settings/CLI/pipeline/benchmark tests | Remove Agy/Gemini cases and use OpenRouter fakes without a network call. |
| `README.md`, `skills/benefits-booklet-compare/SKILL.md`, `pyproject.toml` | Operator docs, local secret setup, marker rename, and provider wording. |

---

### Task 0: Create the implementation branch without touching unrelated work

**Files:** None.

**Interfaces:** The implementation begins on `feature/openrouter-dev-fixtures-recall-eval`; the untracked explainer remains unmodified and unstaged.

- [ ] **Step 1: Inspect the starting state**

Run:

```bash
git status --short --branch
git branch --show-current
```

Expected: branch is `master`; the only pre-existing untracked path is `docs/benefits-packet-preprocessing-explainer.md`.

- [ ] **Step 2: Create and enter the feature branch**

Run:

```bash
git switch -c feature/openrouter-dev-fixtures-recall-eval
git branch --show-current
```

Expected: output is exactly `feature/openrouter-dev-fixtures-recall-eval`.

- [ ] **Step 3: Re-check preservation boundary**

Run:

```bash
git status --short
```

Expected: the untracked explainer is still present; do not add it in any later commit.

### Task 1: Add real three-page developer PDF fixtures and a compact gold set

**Files:**

- Create: `tests/fixtures/build_mock_benefit_pdfs.py`
- Create: `tests/fixtures/mock_old.pdf`
- Create: `tests/fixtures/mock_new.pdf`
- Create: `tests/fixtures/mock_benefits_pages.json`
- Create: `tests/test_mock_fixtures.py`
- Create: `benchmarks/mock-old-national-2025-2026/gold.json`
- Create: `benchmarks/mock-old-national-2025-2026/README.md`

**Interfaces:**

- `build_mock_benefit_pdfs(old_source: Path, new_source: Path, destination: Path) -> tuple[Path, Path]` creates `mock_old.pdf` and `mock_new.pdf` by copying source pages `(4, 18, 19)` and `(4, 20, 21)` respectively.
- Manifest fields are `schema_version`, `source_documents`, `fixture_documents`, `fixture_page_map`, and `sha256`; all page numbers in `fixture_page_map` are one-based.
- Compact gold anchors use `fixture_old_pages`/`fixture_new_pages`, never full-booklet `old_pages`/`new_pages`.

- [ ] **Step 1: Write failing fixture tests**

```python
def test_committed_mock_pdfs_have_locked_page_counts_and_content() -> None:
    old = FIXTURES / "mock_old.pdf"
    new = FIXTURES / "mock_new.pdf"
    assert PdfReader(str(old)).get_num_pages() == 3
    assert PdfReader(str(new)).get_num_pages() == 3
    assert "$3,300" in extract_pdf(old).pages[0].text
    assert "$3,400" in extract_pdf(new).pages[0].text
    assert "$235" in extract_pdf(old).pages[1].text
    assert "$238" in extract_pdf(new).pages[1].text
    assert "$3,800" in extract_pdf(old).pages[2].text
    assert "$3,900" in extract_pdf(new).pages[2].text


def test_manifest_preserves_original_page_provenance() -> None:
    manifest = json.loads(MANIFEST.read_text())
    assert manifest["fixture_page_map"]["old"] == [4, 18, 19]
    assert manifest["fixture_page_map"]["new"] == [4, 20, 21]
    assert manifest["fixture_documents"]["old"]["page_count"] == 3
    assert manifest["fixture_documents"]["new"]["page_count"] == 3
```

- [ ] **Step 2: Run the focused test and verify it fails**

Run: `uv run pytest tests/test_mock_fixtures.py -v`

Expected: FAIL because the fixture files and manifest do not exist.

- [ ] **Step 3: Implement a reproducible page-copy helper**

```python
OLD_SOURCE_PAGES = (4, 18, 19)
NEW_SOURCE_PAGES = (4, 20, 21)


def _copy_pages(source: Path, pages: tuple[int, ...], output: Path) -> None:
    reader = PdfReader(str(source))
    writer = PdfWriter()
    for page_number in pages:
        writer.add_page(reader.pages[page_number - 1])
    with output.open("wb") as handle:
        writer.write(handle)
```

The script must require explicit `--old-source`, `--new-source`, and `--output-dir` arguments. It must reject a page count different from `38`/`40`, missing input, encrypted input, and a generated result whose page count is not three.

- [ ] **Step 4: Generate, inspect, and commit the PDF fixtures**

Run:

```bash
uv run python tests/fixtures/build_mock_benefit_pdfs.py \
  --old-source data/old-national-2025-new-hire-benefits-guide.pdf \
  --new-source data/old-national-2026-new-hire-benefits-guide.pdf \
  --output-dir tests/fixtures
pdfinfo tests/fixtures/mock_old.pdf
pdfinfo tests/fixtures/mock_new.pdf
```

Expected: both outputs are unencrypted PDFs with exactly three pages. Record output SHA-256 values in the manifest after generation. Do not add either ignored full source PDF.

- [ ] **Step 5: Write compact provisional gold data and documentation**

Use these non-negative-control anchors: `healthcare-fsa-limit`, `dependent-care-fsa-limit`, `fsa-carryover`, `parking-transit-limit`, `vytlone-network-added`, `no-cost-maintenance-medication`, `medical-premium-employee-only-under-50k`, `medical-premium-employee-only-50k-plus`, and `hsa-contribution-limits`. The two page-1 additions require an absence-search record over all three old fixture pages; do not label VytlOne a rename because the old MaxorPlus text is outside this compact fixture. Add `hsa-company-contribution-unchanged` as an explicit non-change control, not a recall anchor. The README must say the compact set is `provisional_machine_assisted`, can support development regression tests only, and requires SME review before business use.

- [ ] **Step 6: Run fixture checks and commit**

Run: `uv run pytest tests/test_mock_fixtures.py -v`

Expected: PASS.

```bash
git add tests/fixtures/build_mock_benefit_pdfs.py tests/fixtures/mock_old.pdf tests/fixtures/mock_new.pdf tests/fixtures/mock_benefits_pages.json tests/test_mock_fixtures.py benchmarks/mock-old-national-2025-2026
git commit -m "test: add compact benefits PDF fixtures"
```

### Task 2: Establish the OpenRouter-only configuration and provider-neutral contracts

**Files:**

- Modify: `src/benefits_compare/settings.py`
- Modify: `src/benefits_compare/contracts.py`
- Modify: `src/benefits_compare/__init__.py`
- Modify: `src/benefits_compare/assess.py`
- Modify: `src/benefits_compare/pipeline.py`
- Modify: `src/benefits_compare/cli.py`
- Create: `.env.example`
- Modify: `.gitignore`
- Modify: `pyproject.toml`
- Test: `tests/test_settings.py`
- Test: `tests/test_contracts.py`
- Test: `tests/test_pipeline.py`
- Test: `tests/test_cli.py`

**Interfaces:**

```python
@dataclass(frozen=True)
class HarnessSettings:
    openrouter_api_key: str
    openrouter_model: str
    openrouter_base_url: str = "https://openrouter.ai/api/v1/chat/completions"
    packet_timeout_seconds: int = 180
    max_packet_attempts: int = 1


class LlmPreflight(FrozenContract):
    complete: bool
    executable: str
    version: str | None
    model: str | None
    error_code: str | None
    warnings: tuple[str, ...] = ()
    details: JsonMap = Field(default_factory=dict)
```

- [ ] **Step 1: Write failing settings and CLI tests**

```python
def test_openrouter_requires_key_and_explicit_model() -> None:
    with pytest.raises(ConfigurationError, match="OPENROUTER_API_KEY is required"):
        HarnessSettings.from_env({"BENEFITS_COMPARE_OPENROUTER_MODEL": "vendor/model"})
    with pytest.raises(ConfigurationError, match="BENEFITS_COMPARE_OPENROUTER_MODEL is required"):
        HarnessSettings.from_env({"OPENROUTER_API_KEY": "test-key"})


def test_legacy_provider_settings_are_rejected() -> None:
    with pytest.raises(ConfigurationError, match="no longer supported"):
        HarnessSettings.from_env({
            "OPENROUTER_API_KEY": "test-key",
            "BENEFITS_COMPARE_OPENROUTER_MODEL": "vendor/model",
            "BENEFITS_COMPARE_PROVIDER": "antigravity",
        })


def test_cli_model_must_match_openrouter_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("BENEFITS_COMPARE_OPENROUTER_MODEL", "vendor/model")
    assert main(base_args("--model", "other/model")) == 2


def test_cli_loads_dotenv_without_overwriting_explicit_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[bool] = []
    monkeypatch.setattr(
        "benefits_compare.cli.load_dotenv",
        lambda *, override: calls.append(override),
    )
    monkeypatch.setenv("OPENROUTER_API_KEY", "explicit-test-key")
    monkeypatch.setenv("BENEFITS_COMPARE_OPENROUTER_MODEL", "explicit/model")
    monkeypatch.setattr("benefits_compare.cli.build_runner", lambda settings: fake_runner())
    monkeypatch.setattr("benefits_compare.cli.run_comparison", lambda *args: complete_result())
    assert main(base_args()) == 0
    assert calls == [False]
```

- [ ] **Step 2: Run focused tests and verify failure**

Run: `uv run pytest tests/test_settings.py tests/test_cli.py tests/test_contracts.py -v`

Expected: FAIL because settings retain Agy/Gemini provider selection and `GeminiPreflight`.

- [ ] **Step 3: Implement exact configuration policy**

Add `python-dotenv>=1.1,<2` to production dependencies. Add `.env` to `.gitignore`, create `.env.example`, and make it contain exactly:

```dotenv
# Copy to .env and replace both values locally. Do not commit .env.
OPENROUTER_API_KEY=
BENEFITS_COMPARE_OPENROUTER_MODEL=
```

In `cli.main()`, call `load_dotenv(override=False)` before `HarnessSettings.from_env()`. `HarnessSettings.from_env()` itself must accept only `OPENROUTER_API_KEY`, `BENEFITS_COMPARE_OPENROUTER_MODEL`, `BENEFITS_COMPARE_TIMEOUT`, `BENEFITS_COMPARE_MAX_PACKET_CHARS`, and an implementation-test-only injected base URL. Reject `BENEFITS_COMPARE_PROVIDER`, `BENEFITS_COMPARE_AGY_BIN`, `BENEFITS_COMPARE_AGY_MODEL`, `BENEFITS_COMPARE_GEMINI_BIN`, `GEMINI_API_KEY`, `GOOGLE_API_KEY`, and Google/Vertex project variables. Error messages must name variables, never their values.

- [ ] **Step 4: Rename the preflight contract and pipeline protocol**

Rename every import and type annotation from `GeminiPreflight` to `LlmPreflight`. Retain `AssessmentPacket`, `PacketResult`, verifier contracts, artifact contracts, and terminal status rules unchanged. `PipelineResult.metadata["versions"]` must record `{"openrouter_api": "chat-completions"}` rather than a CLI version.

- [ ] **Step 5: Make model selection explicit at the CLI boundary**

Construct only `OpenRouterRunner(settings)`. `--model` may be omitted, in which case it takes `settings.openrouter_model`; if provided, it must exactly equal that setting. Never derive the model from API responses or OpenRouter routing metadata.

- [ ] **Step 6: Run the contract suite and commit**

Run: `uv run pytest tests/test_settings.py tests/test_contracts.py tests/test_cli.py tests/test_pipeline.py -v`

Expected: PASS with no Agy/Gemini runner imports.

```bash
git add .gitignore .env.example pyproject.toml src/benefits_compare/settings.py src/benefits_compare/contracts.py src/benefits_compare/__init__.py src/benefits_compare/assess.py src/benefits_compare/pipeline.py src/benefits_compare/cli.py tests/test_settings.py tests/test_contracts.py tests/test_cli.py tests/test_pipeline.py
git commit -m "refactor: configure OpenRouter as the sole LLM provider"
```

### Task 3: Implement bounded OpenRouter packet requests and safe failure semantics

**Files:**

- Create: `src/benefits_compare/openrouter.py`
- Modify: `src/benefits_compare/cli.py`
- Modify: `src/benefits_compare/pipeline.py`
- Test: `tests/test_openrouter.py`
- Test: `tests/test_pipeline.py`

**Interfaces:**

```python
class OpenRouterRunner:
    def __init__(self, settings: HarnessSettings, *, transport: HttpTransport | None = None) -> None: ...
    def preflight(self) -> LlmPreflight: ...
    def run(self, packet: AssessmentPacket) -> PacketResult: ...


def build_request_body(packet: AssessmentPacket, model: str) -> dict[str, object]: ...
def packet_result_from_openrouter(payload: Mapping[str, object], packet: AssessmentPacket) -> PacketResult: ...
```

- [ ] **Step 1: Write a failing request-shape test with a recording transport**

```python
def test_packet_request_is_bounded_and_does_not_leak_local_paths(runner, packet) -> None:
    result = runner.run(packet)
    request = runner.transport.requests[0]
    assert request.full_url == "https://openrouter.ai/api/v1/chat/completions"
    assert request.get_header("Authorization") == "Bearer test-key"
    body = json.loads(request.data)
    assert body["model"] == "vendor/model"
    assert body["response_format"]["type"] == "json_schema"
    assert packet.packet_id in body["messages"][1]["content"]
    assert "/Users/" not in body["messages"][1]["content"]
    assert ".pdf" not in body["messages"][1]["content"]
    assert result.complete is True
```

- [ ] **Step 2: Run focused tests and verify failure**

Run: `uv run pytest tests/test_openrouter.py -v`

Expected: FAIL because `OpenRouterRunner` does not exist.

- [ ] **Step 3: Build the exact JSON request body**

```python
body = {
    "model": model,
    "messages": [
        {"role": "system", "content": SYSTEM_INSTRUCTION},
        {"role": "user", "content": packet.model_dump_json()},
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
```

Set `Content-Type: application/json`, `Accept: application/json`, and `Authorization: Bearer <key>` on the `urllib.request.Request`. Encode JSON with UTF-8. Do not send optional attribution headers until the user explicitly chooses them. Do not log `body`, headers, or raw response content.

- [ ] **Step 4: Implement local preflight and response conversion**

`preflight()` is local-only: reject an absent key/model and otherwise return `LlmPreflight(complete=True, executable="openrouter", version="chat-completions", model=settings.openrouter_model, error_code=None)`. It must make no network call and no model call. `run()` extracts only `choices[0].message.content`, parses one JSON object, and delegates to the existing `packet_result_from_payload()` validator. Record provider-safe usage fields only: `model`, `usage`, and OpenRouter request ID if supplied; never record response text.

- [ ] **Step 5: Add exhaustive failure tests**

Add offline tests for `HTTPError` status `401`, `402`, `408`, `429`, `500`; `URLError`; timeout; non-JSON body; missing `choices`; missing/non-string `message.content`; schema-invalid model JSON; and a response whose provider-reported model differs from the requested model. Map these to stable error codes such as `openrouter_auth_failed`, `openrouter_credit_or_payment_required`, `openrouter_rate_limited`, `openrouter_http_error`, `openrouter_network_error`, `openrouter_timeout`, `openrouter_malformed_response`, `openrouter_schema_invalid`, and `openrouter_model_mismatch`. Every error returns an incomplete packet; none is retried.

- [ ] **Step 6: Confirm pipeline propagation**

Test that one failed packet leads to failed coverage and `RunStatus.INCOMPLETE`; test that no findings result is considered only after every packet succeeds and verification completes. Keep the response body out of `run.json`, recovery snapshots, report, and exception strings.

- [ ] **Step 7: Run focused checks and commit**

Run:

```bash
uv run pytest tests/test_openrouter.py tests/test_pipeline.py -v
uv run ruff check src/benefits_compare/openrouter.py tests/test_openrouter.py
```

Expected: PASS.

```bash
git add src/benefits_compare/openrouter.py src/benefits_compare/cli.py src/benefits_compare/pipeline.py tests/test_openrouter.py tests/test_pipeline.py
git commit -m "feat: run bounded assessments through OpenRouter"
```

### Task 4: Remove unsupported LLM runners and correct operator documentation

**Files:**

- Delete: `src/benefits_compare/gemini_cli.py`
- Delete: `src/benefits_compare/antigravity_cli.py`
- Delete: `src/benefits_compare/resources/gemini-deny-tools.toml`
- Delete: `tests/test_gemini_cli.py`
- Delete: `tests/test_antigravity_cli.py`
- Delete: `tests/fixtures/gemini_error.json`
- Delete: `tests/fixtures/gemini_mixed_models.json`
- Delete: `tests/fixtures/gemini_success.json`
- Modify: `README.md`
- Modify: `skills/benefits-booklet-compare/SKILL.md`
- Modify: `pyproject.toml`
- Modify: `benchmarks/old-national-2025-2026/README.md`
- Test: `tests/test_skill_contract.py`

**Interfaces:** Only `OpenRouterRunner` implements the pipeline’s `AssessmentRunner`/`PreflightRunner` protocol. The opt-in marker is `live_openrouter`, not `live_gemini`.

- [ ] **Step 1: Write failing removal and documentation tests**

```python
def test_no_runtime_module_or_doc_advertises_legacy_llm_provider() -> None:
    tracked_text = read_tracked_text()
    assert "GeminiCliRunner" not in tracked_text
    assert "AntigravityCliRunner" not in tracked_text
    assert "BENEFITS_COMPARE_PROVIDER" not in tracked_text
    assert "live_gemini" not in tracked_text
```

- [ ] **Step 2: Run it and verify failure**

Run: `uv run pytest tests/test_skill_contract.py -v`

Expected: FAIL because legacy providers and documentation are still present.

- [ ] **Step 3: Remove legacy code and references**

Use `git rm` only for the exact paths listed above. Update imports and fakes before deletion so the suite stays importable. Do not delete the general assessment prompts or deterministic evidence logic.

- [ ] **Step 4: Write operator instructions without exposing secrets**

Document this setup pattern only:

```bash
# Copy .env.example to .env, then set both values locally.
uv run benefits-compare --old tests/fixtures/mock_old.pdf --new tests/fixtures/mock_new.pdf --output /private/tmp/benefits-compare-dev --data-classification public
```

State that the model must support OpenRouter chat completions and JSON-schema structured output; verify that capability and pricing on the selected model’s current official page before the first live run. The harness does not test credits during preflight and does not guarantee a request will be free. Declare OpenRouter as an external-processing boundary requiring the existing classification and employer approval gates.

- [ ] **Step 5: Rename and isolate the optional live test**

Change pytest’s default marker exclusion to `not live_openrouter`. The live test must call the compact mock PDFs only, be skipped unless both required environment variables are present, and assert `RunStatus.COMPLETE`, complete verification, and evaluator validity. It must not run in the default suite.

- [ ] **Step 6: Run static removal checks and commit**

Run:

```bash
rg -n "GeminiCliRunner|AntigravityCliRunner|BENEFITS_COMPARE_PROVIDER|live_gemini" src tests README.md skills pyproject.toml benchmarks
uv run pytest tests/test_skill_contract.py -v
```

Expected: `rg` returns no matches; pytest passes.

```bash
git add README.md skills/benefits-booklet-compare/SKILL.md pyproject.toml benchmarks/old-national-2025-2026/README.md tests/test_skill_contract.py
git rm src/benefits_compare/gemini_cli.py src/benefits_compare/antigravity_cli.py src/benefits_compare/resources/gemini-deny-tools.toml tests/test_gemini_cli.py tests/test_antigravity_cli.py tests/fixtures/gemini_error.json tests/fixtures/gemini_mixed_models.json tests/fixtures/gemini_success.json
git commit -m "refactor: retire legacy LLM runners"
```

### Task 5: Move benchmark scoring into a fail-closed, auditable evaluator

**Files:**

- Create: `src/benefits_compare/evaluation.py`
- Create: `tests/test_evaluation.py`
- Modify: `tests/test_benchmark.py`
- Modify: `benchmarks/mock-old-national-2025-2026/gold.json`
- Modify: `benchmarks/mock-old-national-2025-2026/README.md`
- Modify: `benchmarks/old-national-2025-2026/README.md`

**Interfaces:**

```python
class RecallMetrics(FrozenContract):
    benchmark_id: str
    review_status: str
    valid: bool
    gate_reasons: tuple[str, ...]
    eligible_anchor_ids: tuple[str, ...]
    matched_anchor_ids: tuple[str, ...]
    missed_anchor_ids: tuple[str, ...]
    recall_by_materiality: dict[str, float]
    denominator_by_materiality: dict[str, int]
    numerator_by_materiality: dict[str, int]
    extras: tuple[str, ...]
    rejected_finding_ids: tuple[str, ...]
    negative_control_violations: tuple[str, ...]


def evaluate_recall(
    result: PipelineResult,
    gold: BenchmarkGold,
    *,
    expected_input_hashes: Mapping[str, str],
    require_sme_review: bool = True,
) -> RecallMetrics: ...
```

- [ ] **Step 1: Write failing evaluator tests for valid, invalid, and partial conditions**

```python
def test_incomplete_or_unreviewed_input_has_no_recall() -> None:
    metrics = evaluate_recall(incomplete_result(), provisional_gold(), expected_input_hashes=HASHES)
    assert metrics.valid is False
    assert metrics.recall_by_materiality == {}
    assert "run_status_incomplete" in metrics.gate_reasons
    assert "gold_not_sme_reviewed" in metrics.gate_reasons


def test_valid_score_exposes_numerator_denominator_and_misses() -> None:
    metrics = evaluate_recall(complete_result_with_one_medium_miss(), sme_gold(), expected_input_hashes=HASHES)
    assert metrics.valid is True
    assert metrics.numerator_by_materiality["medium"] == 2
    assert metrics.denominator_by_materiality["medium"] == 3
    assert metrics.recall_by_materiality["medium"] == pytest.approx(2 / 3)
    assert metrics.missed_anchor_ids == ("parking-transit-limit",)
```

- [ ] **Step 2: Run evaluator tests and verify failure**

Run: `uv run pytest tests/test_evaluation.py -v`

Expected: FAIL because scoring remains embedded in `tests/test_benchmark.py` and does not expose auditable counts/gates.

- [ ] **Step 3: Implement strict benchmark and run identity gates**

Before matching any anchor, require all of the following:

1. `result.run_status is RunStatus.COMPLETE`.
2. `result.verification is not None and result.verification.complete`.
3. Both current input hashes from `result.metadata["input_hashes"]` exactly match the manifest’s committed `fixture_documents` hashes.
4. `gold.schema_version == 2`, a non-empty `benchmark_id`, unique anchor IDs, recognized materiality, and every required-side page reference is inside `1..3` (an addition/removal may have an empty absent-side page list).
5. `gold.review_status == "sme_reviewed"` when `require_sme_review=True`.

Return every failing condition in sorted `gate_reasons`; set `valid=False`, all recall maps empty, and do not calculate a denominator. The compact committed gold starts provisional, so the normal developer acceptance test must call `require_sme_review=False` and display that status; no test may represent it as production recall.

- [ ] **Step 4: Preserve and strengthen one-to-one evidence matching**

Port the current category/value/population/evidence-page/absence-provenance checks from `tests/test_benchmark.py`. A finding may match at most one eligible anchor; an anchor may match at most one finding. Negative controls never enter the denominator; matching one appends a violation and the finding remains unsupported. Findings rejected by verification never match an anchor and appear in `rejected_finding_ids`. Unmatched accepted findings become `extras` and never improve recall.

- [ ] **Step 5: Test metric-inflation attacks**

Add cases for duplicate finding copies, duplicate gold IDs, a full-booklet result evaluated against a mock fixture manifest, mismatched hash, stale fixture hash, missing evidence ID, page outside the three-page range, model-only added claim without absence provenance, wrong population, wrong numeric value, a verifier-rejected high finding, negative-control finding, and a complete-with-warnings run. Each must either reduce recall via a recorded miss or invalidate the result; none may increase it.

- [ ] **Step 6: Replace test-local scorer and update benchmark docs**

Delete `BenchmarkMetrics`, `score_against_gold`, and supporting test-only helpers after equivalent coverage exists in `tests/test_evaluation.py`. Keep end-to-end fixture extraction/diff tests in `tests/test_benchmark.py`, but invoke `evaluate_recall()` and assert `valid`, review status, exact numerator/denominator, anchors, misses, extras, rejected findings, and negative-control violations.

- [ ] **Step 7: Run evaluator and benchmark tests and commit**

Run:

```bash
uv run pytest tests/test_evaluation.py tests/test_benchmark.py tests/test_mock_fixtures.py -v
uv run ruff check src/benefits_compare/evaluation.py tests/test_evaluation.py tests/test_benchmark.py
```

Expected: PASS with no recall value for invalid or provisional-production evaluations.

```bash
git add src/benefits_compare/evaluation.py tests/test_evaluation.py tests/test_benchmark.py benchmarks/mock-old-national-2025-2026 benchmarks/old-national-2025-2026/README.md
git commit -m "feat: make benchmark recall auditable and fail closed"
```

### Task 6: Execute the offline regression suite and perform the deferred live gate

**Files:** No new files unless a test exposes an implementation defect.

**Interfaces:** Default CI is fully offline. The separately authorized live gate runs only after the user provides the OpenRouter model choice and sets the key locally.

- [ ] **Step 1: Run all offline quality checks**

Run:

```bash
uv run pytest -m "not live_openrouter" -v
uv run ruff check src tests
uv run python -m compileall -q src
git diff --check
git status --short --branch
```

Expected: tests, Ruff, compilation, and whitespace check pass. `git status` may still show the user-owned untracked explainer; it must not be staged or committed.

- [ ] **Step 2: Inspect the branch history and committed scope**

Run:

```bash
git log --oneline master..HEAD
git diff --name-status master...HEAD
```

Expected: only the five task commits and files named in this plan; full source PDFs and unrelated explainer absent.

- [ ] **Step 3: Pause for user-provided OpenRouter model and local key**

Do not run a live HTTP request until the user has filled both required values in the repository-root `.env`. Before the live request, verify the selected model’s current OpenRouter documentation for chat-completions JSON-schema support, pricing, provider routing behavior, context limits, and any data-retention terms. Record the model choice and the documentation URL in the implementation handoff, never the key.

- [ ] **Step 4: Run one bounded compact-fixture live acceptance test after authorization**

Run:

```bash
uv run pytest -m live_openrouter tests/test_benchmark.py::test_live_mock_comparison_is_opt_in -v
```

Expected: either a complete, verifiable result with an explicitly provisional metric (unless SME approval is later supplied), or a truthful failed/incomplete result with an OpenRouter error code. Never convert a provider failure, insufficient credit, rate limit, incomplete coverage, or benchmark gate failure into a recall claim.

## Final Verification Checklist

- [ ] Feature branch exists; no worktree was created.
- [ ] `mock_old.pdf` and `mock_new.pdf` are committed, unencrypted, three pages each, and match their manifest hashes.
- [ ] Fixture pages retain provenance to old `(4, 18, 19)` and new `(4, 20, 21)` source pages.
- [ ] OpenRouter is the sole LLM execution path; no Agy/Gemini fallback, credentials, or raw content is persisted.
- [ ] Selected OpenRouter model is required, explicit, and verified before the first live call.
- [ ] Offline suite proves HTTP request bounds, error mapping, verification propagation, and no-network behavior.
- [ ] Recall reports numerator, denominator, matched and missed anchors, extras, rejections, controls, fixture identity, and review status.
- [ ] Any incomplete run, mismatched fixture, or unreviewed gold returns no recall value.
- [ ] Full offline suite, Ruff, compilation, and `git diff --check` pass before any integration decision.

## Deferred Decisions

1. The exact `BENEFITS_COMPARE_OPENROUTER_MODEL` value is intentionally unresolved until the user adds it to `.env`. No implementation default is permitted.
2. The API key is stored only in the gitignored repository-root `.env`, never in version control or chat. The worker only checks both required variables are present.
3. SME approval of the compact gold set remains a business decision. Without it, results are development regression metrics only.
4. Whether to retain the old full-booklet benchmark after compact-fixture adoption is a later coverage decision; this plan keeps it as an offline extraction regression but does not report it as trusted business recall.
