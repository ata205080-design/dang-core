# Phase 137 — n8n-Optional Provider Runtime

Date: 2026-11-30
Branch: `feature/operation-ledger-outbox`

## Objective

Remove the requirement that the DANG Agent Core runtime must have n8n configured before it can start. Keep n8n fully supported when configured, while allowing API-only, MCP-only, or no-external-tool-provider deployments.

## Implemented

### Runtime construction

Updated `apps/api/src/dang/core/runtime_factory.py`:

- `DANG_N8N_WEBHOOK_URL` and `DANG_N8N_SHARED_SECRET` are now optional as a pair.
- If exactly one is supplied, runtime construction fails with a configuration error.
- If both are supplied, the existing `N8nAdapter` is constructed as before; HTTPS validation and the minimum 32-character secret requirement remain.
- API and MCP adapters are registered independently when their server-owned target catalogs are configured.
- The runtime can construct Agent Core with an empty provider router when no external tool provider is configured. This keeps chat/RAG runtime construction independent from n8n; tool calls to unavailable providers fail closed.

### Provider routing and operation outcomes

Updated `apps/api/src/dang/tools/adapters/routing.py`:

- Empty adapter maps are allowed.
- A valid provider without a configured adapter returns a definitive `failed / PROVIDER_NOT_CONFIGURED` result.
- There is still no fallback to another provider.

Updated `apps/api/src/dang/tools/operation_handler.py`:

- A durable operation that returns `PROVIDER_NOT_CONFIGURED` is finalized as a deterministic non-execution failure, not quarantined as an ambiguous external side effect.
- Other failed/accepted executor outcomes retain conservative unknown-outcome handling.

### Regression coverage

- Runtime can start with no n8n/API/MCP adapter.
- MCP-only runtime starts without n8n.
- Partial n8n configuration is rejected.
- Existing configured n8n path remains covered.
- Router with no providers and router with an unavailable selected provider fail closed without fallback.
- Durable operation with an unavailable provider becomes `final_failure`.
- API and Local adapters accept durable contract `1.2`, in addition to legacy/synchronous payloads.

## Configuration behavior

| n8n URL | n8n secret | Result |
|---|---|---|
| absent | absent | Runtime starts without n8n |
| present | present and valid | Existing n8n adapter is enabled |
| present | absent | Startup rejected |
| absent | present | Startup rejected |
| present | too short | Startup rejected |

API and MCP remain independent optional providers and require their own server-side target catalogs and secret references.

## Non-actions

- No n8n workflow, credential, activation, or existing webhook URL was changed.
- No Supabase migration, schema, RLS policy, RPC, row, storage object, or secret was changed.
- No worker/scheduler, billing, production configuration, merge, or deployment was activated.
- `main` remains unchanged; PR #4 remains open and unmerged.

## Validation status

- Source and regression tests were read back from the target branch.
- Tests and Ruff have not been successfully executed.
- The latest relevant GitHub Actions run, `46312682563`, completed as failed; job `141502437386` returned `steps: null` and no job log URL. Its root cause is unknown. No test-pass claim is made.
