# Phase 104 — Automatic Tool Usage Metering and Secret Resolution Gap Audit

Date: 2026-11-29
Branch: `integration/dang-backend-safe-consolidation-2026-11-29`
Scope: read-only source audit; report only.

## Executive result

The repository contains a tenant-scoped billing usage service and an append-only financial ledger foundation. However, the production Agent Core / ToolDispatcher execution path does not automatically invoke that billing service for tool executions. The billing API exposes a separate authenticated `POST /v1/billing/usage` endpoint; this is not evidence that each successful, failed, accepted, or retried tool execution is metered.

The inspected backend also has no concrete `secret://` resolver, OAuth grant lifecycle, or tenant-owned API/MCP connection credential adapter. The connector manifest's secret reference is therefore metadata, not a credential-resolution capability.

This audit does not establish whether external Cloudflare, Neon, n8n, or hosting configuration contains a secret manager. The conclusion is limited to the inspected DANG backend repository and runtime wiring.

## Evidence

### 1. Billing components already exist and must be preserved

- `apps/api/src/dang/billing/contracts.py` defines usage categories including `tool_execution` and `workflow_execution`, plus usage records and ledger entry types.
- `apps/api/src/dang/billing/service.py` implements `BillingService.record_usage`, calls the tenant-authenticated `record_billing_usage` RPC, validates the response, and returns both usage-record and ledger-entry IDs.
- `apps/api/src/dang/billing/api.py` exposes authenticated `POST /v1/billing/usage` and `GET /v1/billing/ledger/{organization_id}`.
- `supabase/migrations/20261127090000_dang_billing_foundation.sql` defines plans, subscriptions, usage records, append-only ledger entries, and provider-event storage.
- `supabase/migrations/20261127093000_dang_billing_usage_metering.sql` defines pricing rates and an atomic, idempotent `record_billing_usage` RPC that inserts the usage record and corresponding charge ledger entry together.

These are existing assets. Do not replace them with a second billing schema, ledger, or metering subsystem.

### 2. Automatic execution metering is not wired in the inspected runtime

- `apps/api/src/dang/core/runtime_factory.py` constructs `SupabaseToolRegistry`, `SupabaseExecutionPersistence`, and one `ToolDispatcher` with `N8nAdapter`. It does not construct or inject `BillingService` or a usage-metering port.
- `apps/api/src/dang/tools/dispatcher.py` owns the actual execution boundary, idempotency reservation, approvals, executor invocation, output validation, and final status persistence. The reviewed implementation contains no call to `BillingService.record_usage` or another usage recorder.
- `apps/api/src/dang/core/agent.py` dispatches tool steps and maps execution statuses but does not record metered usage.
- `TrustedExecutionContext` in `apps/api/src/dang/tools/contracts.py` contains trusted actor and tenant identifiers but deliberately does not contain a user access token.
- The billing SQL RPC requires `auth.uid()` and active organization membership. Therefore, a future metering adapter must preserve the existing authenticated-user authorization contract or introduce a separately reviewed, narrowly scoped server-side contract. It must not casually call the current RPC with a service-role token or expose a bearer token to executors/models.

Consequences:
- A client can call the usage endpoint manually, but that does not prove execution-based metering is complete.
- Tool and workflow usage can be omitted unless another external, verified caller records it.
- Adding API/MCP adapters without a central metering seam risks inconsistent charging across n8n, API, and MCP.

### 3. Connector credential lifecycle is not implemented in the inspected backend

- `ToolDefinition` currently contains a workflow ID, registry record ID, roles, risk/approval policy, schemas, and timeout. It has no typed executor protocol, connector-instance ID, approved operation ID, secret reference, or manifest-version identity.
- `SupabaseToolRegistry` resolves `tool_registry` and `workflow_registry` rows into n8n workflow-backed tool definitions. It does not resolve tenant-owned API/MCP connection instances.
- The production factory injects only `N8nAdapter`.
- No concrete secret resolver, OAuth grant/token refresh lifecycle, or API/MCP connection credential adapter was found in the inspected backend package tree.

The existing `secret://` reference in connector metadata must remain a reference only. It must never be treated as a literal credential, fetched by the model, or stored as plaintext in ordinary registry configuration.

## Required implementation order

1. Preserve the existing billing tables, RPC, API, plan catalog, Google Play lifecycle, and ledger.
2. Define a narrow `UsageRecorder` port at the central execution boundary. It should receive trusted tenant/actor identity, registered tool identity, protocol, terminal/accepted status, quantity/unit, provider metadata, and a deterministic idempotency key. It must never receive model-authored pricing or arbitrary metadata.
3. Decide and document the authenticated billing call path before coding. The current SQL RPC depends on `auth.uid()`; do not silently change this security model. A request-scoped, user-token-backed recorder is one possible compatibility path, provided the token remains server-side and is never placed in the executor payload or logs. Any service-role alternative requires a separate narrow SQL authorization design and review.
4. Define charging semantics explicitly: whether accepted/uncertain external outcomes are charged, whether failed pre-dispatch validations are not charged, and whether retries/replays produce one ledger entry. Reuse existing idempotency and ledger keys; do not charge a replay twice.
5. Define a server-side `SecretResolver` abstraction and identify the actual vault/provider already configured by the deployment before implementing one. Support references and least-privilege scopes, redaction, rotation/revocation, and no secret values in model context, tool payloads, logs, or database registry rows.
6. Only after exact baseline migration sources are recovered and the existing schema is mapped, add tenant connection-instance and OAuth lifecycle persistence if genuinely absent. Do not guess table names or write migrations from the current metadata-only manifest.
7. Implement API/MCP executors behind the existing single `ToolDispatcher`; route all protocols through the same authorization, approval, idempotency, timeout, output validation, uncertain-outcome handling, audit, and metering boundaries.
8. Add tests for one-charge replay, idempotency conflict, failed preflight, uncertain accepted outcomes, tenant isolation, user-token isolation, secret redaction, token rotation/revocation, and consistent charging across n8n/API/MCP.

## Safety and verification status

- Report only; no application code or dependencies changed.
- No Supabase or Neon database/schema/data changes.
- No Storage policy changes.
- No n8n workflow activation or edits.
- No Cloudflare configuration changes.
- No payment provider, billing rate, subscription, or financial ledger changes.
- No secrets or environment variables read or modified.
- No production deployment, PR merge, or default-branch changes.
- No tests were run in this phase; no test result is claimed.

## Next gate

Before adding transport adapters, inspect the existing deployment's secret-management configuration and recover the exact missing canonical migration sources. Then implement the shared execution target + secret resolver + usage recorder as backward-compatible ports, retaining the current n8n adapter as the default until cross-protocol contract tests pass.
