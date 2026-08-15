# Antigravity CLI Provider Design

**Date:** 2026-08-15  
**Status:** Approved for implementation  
**Branch:** `codex/benefits-booklet-compare`

## Context

Google retired Gemini CLI consumer authentication for Gemini Code Assist individuals and Google AI Pro accounts. This repository's deterministic extraction, alignment, diff, verification, and reporting pipeline remains valid, but its semantic-review subprocess must use the installed Antigravity CLI (`agy`).

The local installation is `agy` 1.1.4 and exposes Gemini 3.5 Flash models. Its headless JSON mode returns a machine-readable envelope with `conversation_id`, `status`, `response`, `structured_output`, and usage metadata.

## Goal

Allow the existing benefits comparison pipeline to send the same bounded assessment packets to Antigravity CLI and consume structured assessment results without changing the packet, finding, evidence, verification, or report contracts.

## Design

Add a provider-specific `AntigravityCliRunner` implementing the existing runner surface:

- `preflight() -> GeminiPreflight`
- `run(packet: AssessmentPacket) -> PacketResult`

Select the provider through `HarnessSettings`. Antigravity is the default for this branch; the legacy Gemini CLI runner remains available as an explicit compatibility provider. The logical harness model remains `gemini-3.5-flash`. Antigravity maps it to the installed model label `Gemini 3.5 Flash (High)`, configurable through an Antigravity-specific environment setting.

Each Antigravity call uses an argument vector equivalent to:

```text
agy --print <bounded-prompt>
    --output-format json
    --json-schema <assessment-schema>
    --model "Gemini 3.5 Flash (High)"
    --mode plan
    --print-timeout <seconds>s
```

The packet JSON is embedded in the prompt argument, never passed through a shell. The prompt explicitly forbids tools, file access, and conversation continuation. The temporary working directory contains no source documents or credentials. No `--continue` or `--conversation` option is used; Antigravity headless calls are stateless by default. The returned `conversation_id` is retained only as the existing packet diagnostic session identifier.

The runner parses the Antigravity envelope and prefers `structured_output`. It rejects non-success statuses, missing structured output, model mismatch, malformed finding data, authentication failures, and timeouts using the existing fail-closed `PacketResult` behavior. Usage metadata is preserved in `PacketResult.stats`.

Authentication continues to use the locally authenticated CLI account. The harness does not read or copy credentials and does not add API-key, Vertex, or paid-overage fallbacks.

## Configuration

The provider configuration will expose:

- provider selection, defaulting to `antigravity`;
- `agy` executable override, defaulting to `agy`;
- Antigravity model override, defaulting to `Gemini 3.5 Flash (High)`;
- existing packet timeout and packet-size limits.

The public `--model gemini-3.5-flash` contract remains unchanged so existing commands and artifacts remain comparable.

## Testing and acceptance

Test-first coverage will include:

- provider and model settings parsing and validation;
- exact Antigravity argument construction, including no shell and plan mode;
- successful structured-output parsing and usage preservation;
- authentication, non-success status, malformed envelope, model mismatch, and timeout failures;
- preflight version/model checks;
- confirmation that no Gemini session-delete command is attempted;
- existing offline suite, formatting, lint, and diff checks;
- one real Antigravity preflight and one real two-PDF comparison using the installed Google-authenticated `agy` CLI.

The final live run must produce the existing `findings.json`, `broker-review.md`, `run.json`, and evidence artifacts, with skipped oversized packets still reported as incomplete coverage according to the already implemented 40,000-character limit.
