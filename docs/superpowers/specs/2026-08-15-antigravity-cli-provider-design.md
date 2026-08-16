# Agy-Only LLM Runner Design Amendment

**Date:** 2026-08-15
**Status:** Approved direction; implementation update pending
**Supersedes:** Gemini CLI sections of `2026-08-15-benefits-booklet-comparison-harness-design.md`
**Verified local runtime:** Antigravity CLI (`agy`) 1.1.13

## Context

Antigravity CLI (`agy`) is the supported local consumer CLI for the user's Google-authenticated AI subscription. The benefits comparison pipeline already has an Antigravity adapter, but it still retains a legacy Gemini CLI provider and pins `Gemini 3.5 Flash (High)`. That no longer matches the target architecture or the original goal of proving that a low-tier model can perform reliable benefits comparison when surrounded by a strong deterministic harness.

Live read-only inspection on this Mac confirmed that `agy --output-format json models` exposes the stable model slug `gemini-3.7-flash-low`. The same inspection confirmed that telemetry and G1 credit use are disabled and non-workspace access is false. These settings are preconditions, not assumptions.

## Decision

Version 1 will use only the official `agy` executable. Remove the Gemini CLI provider, its OAuth/session-cleanup logic, and provider-selection settings.

Pin every semantic assessment to:

```text
gemini-3.7-flash-low
```

Do not use display labels, Auto routing, Pro models, API keys, Vertex AI, G1 credits, or paid-overage paths. Require `agy >=1.1.12`; this is the first verified plan floor supporting stable model slugs and machine-readable model/config inspection. The currently installed 1.1.13 remains the live verification target.

## Preflight

Preflight performs three non-document, zero-token checks:

1. `agy --version`
2. `agy --output-format json models`
3. `agy --output-format json --print-timeout 30s -p /config`

It requires:

- CLI version at least 1.1.12;
- model ID `gemini-3.7-flash-low` in `command.data.models`;
- `enableTelemetry == false`;
- `useG1Credits == false`;
- `allowNonWorkspaceAccess == false`.

Preflight does not make a model call. The first retained conversation is the first real assessment packet.

## Packet Invocation

Each bounded packet is sent with a direct argument vector equivalent to:

```text
agy --output-format json
    --print-timeout 180s
    --model gemini-3.7-flash-low
    --mode plan
    --sandbox
    --disable-slash-commands
    --log-file /private/tmp/benefits-compare-run/agy.log
    --json-schema /private/tmp/benefits-compare-run/assessment.schema.json
    --print "bounded prompt plus packet JSON"
```

The process runs with `shell=False` in a mode-0700 temporary directory containing only the response schema and temporary log. It receives no source PDF paths, added directories, plugins, agents, continuation IDs, or permission-bypass flags. The harness never uses `--continue`, `--conversation`, `--add-dir`, `--agent`, `--new-project`, or `--dangerously-skip-permissions`.

Antigravity print mode accepts the prompt as an argument rather than standard input. Therefore bounded packet content may be visible briefly to other processes owned by the same local user. This limitation must appear in the operator documentation.

The runner parses `conversation_id`, `status`, `structured_output`, `usage`, `duration_seconds`, and `num_turns`. `status` must be `SUCCESS`; `structured_output` must satisfy both the CLI JSON Schema and the existing Pydantic assessment contract.

## Retention and Privacy

Antigravity exposes persistent conversations and does not document a headless conversation-delete command. The harness must not describe one-shot calls as unretained or stateless.

For every packet:

- record the returned conversation ID in `run.json`;
- label retention as `antigravity-managed`;
- never resume that conversation;
- delete the temporary schema and log after parsing;
- mark an approved-internal run `complete_with_warnings` when conversations cannot be deleted;
- treat retention as informational for public booklets.

The existing classification and employer-approval gate remains mandatory. Telemetry-disabled status does not substitute for employer authorization or Google's applicable terms.

## Stable Contracts

Rename the provider-specific `GeminiPreflight` contract to `LlmPreflight`. The packet, finding, evidence, verification, report, and exit-code contracts remain unchanged.

`run.json` records:

- provider: `antigravity-cli`;
- executable and CLI version;
- exact model slug;
- preflight config results;
- conversation IDs and retention mode;
- per-packet usage and warnings.

## Acceptance

- Offline tests make no `agy` calls.
- Live preflight consumes zero model tokens and creates no conversation.
- Every real packet uses `gemini-3.7-flash-low`, plan mode, sandboxing, disabled slash expansion, JSON Schema, direct argv, and a bounded timeout.
- Legacy Gemini provider files, tests, settings, markers, and documentation are removed.
- No raw credentials, complete prompts, source PDFs, or default Antigravity logs enter repository artifacts.
- All prior recall, evidence, and incomplete-run gates remain unchanged.

## Current Official References

- [Antigravity CLI overview](https://antigravity.google/docs/cli/overview)
- [Permissions](https://antigravity.google/docs/cli/permissions)
- [Settings and data collection](https://antigravity.google/docs/settings)
- [Official CLI repository](https://github.com/google-antigravity/antigravity-cli)
- [Official releases](https://github.com/google-antigravity/antigravity-cli/releases)
