# Phase 105 — Metering and Connector Credential Implementation Gate

Date: 2026-11-29  
Branch: `integration/dang-backend-safe-consolidation-2026-11-29`  
Scope: source and deployment-metadata inspection only. No runtime, database, n8n, Cloudflare, payment, or production changes.

## Decision

Do not wire automatic tool billing or introduce a new API/MCP credential vault yet. The code has a safe central execution boundary and a user-authenticated billing RPC, but the required pricing and outcome policy are not fully established. The inspected Cloudflare Worker contains platform/gateway secrets, not evidence of a tenant-scoped API/MCP credential lifecycle. Inventing either would risk charging incorrectly or creating a second secrets system.

## Verified source facts

### 1. Central execution boundary and authenticated request token

- `apps/api/src/dang/core/agent.py` accepts `access_token` for knowledge search, but does not pass it to `ToolDispatcher.dispatch`.
- `apps/api/src/dang/app.py` already receives the verified bearer token on `POST /v1/agent/run` and passes it to `AgentCore.handle`.
- `TrustedExecutionContext` deliberately contains identity and authorization data, not a bearer token. Keep it that way; never put tokens in the model prompt, tool payload, logs, trace context, or persisted execution snapshots.
- `apps/api/src/dang/core/runtime_factory.py` creates one `ToolDispatcher`, one `SupabaseExecutionPersistence`, and injects `N8nAdapter` as the sole executor.
- `apps/api/src/dang/tools/dispatcher.py` owns approval, idempotency reservation/replay, executor invocation, output validation, and uncertain-outcome handling. It is the correct future point for a narrow `UsageRecorder` port, not a parallel billing path in each adapter.

### 2. Existing billing must be preserved

- `BillingService.record_usage` calls the existing `record_billing_usage` RPC using the verified user access token.
- The RPC checks `auth.uid()` and `private.is_org_member(p_organization_id)`, then atomically writes a usage record and its charge ledger entry.
- Billing idempotency is scoped by organization and idempotency key. A replay must submit identical category, quantity, unit, provider/model, and metadata or the RPC rejects it.
- Existing categories include `tool_execution` and `workflow_execution`. The current rate table resolves price by category, unit, currency, provider/model, and effective dates.

### 3. Pricing is not ready to support automatic execution charges

- The checked-in billing migrations create the usage-rate catalog and RPC but the inspected migration sources do not seed an agreed `tool_execution` unit/rate.
- The repository does not establish whether a billable unit means one dispatched tool, one completed tool, one n8n workflow, or some combination.
- The current dispatcher distinguishes `SUCCEEDED`, `FAILED`, `ACCEPTED`/uncertain, replay, and awaiting-approval. A failed or uncertain external call may already have incurred provider cost; charging or not charging cannot be inferred safely.
- Until rate units and the charge policy are explicit, wiring the RPC could cause every tool call to fail metering because no matching active rate exists, or could charge incorrectly.

### 4. Credential inventory — bounded evidence only

- The Cloudflare account currently exposes a Worker named `dang-gateway-test` and a separate `dang-gateway-test-login` Worker.
- Read-only Worker settings for `dang-gateway-test` show secret bindings for gateway HMAC and the n8n webhook key, plus non-secret configuration and a Hyperdrive binding. Secret values were not read.
- The n8n URL configured on that test Worker is a `webhook-test` endpoint. This is not evidence of a production connector endpoint.
- These bindings are platform/gateway credentials. They do not establish a tenant-owned API/MCP connection registry, OAuth consent/refresh/revocation lifecycle, secret references, per-tenant scopes, or connector-specific credential resolution.
- The checked Neon project `dang-enterprise` had no user tables on its production branch at inspection time. No tenant credential vault was evidenced there. This is not a claim about external secret managers or uninspected environments.

## Safe implementation contract for the next gate

1. Preserve `BillingService`, `record_billing_usage`, existing ledger schema, and current subscription/entitlement rules.
2. Agree and document billable unit(s), price owner, and treatment of success, failure, accepted/uncertain, replay, and awaiting-approval before enabling automatic charging.
3. Add a narrow `UsageRecorder` dependency to the existing dispatcher only after policy approval. Supply the verified user token as a short-lived explicit method argument from the authenticated request path; do not add it to `TrustedExecutionContext` or the executor payload.
4. Use a deterministic, tenant-scoped billing idempotency key derived from the exact tool execution identity. Replays must not create another charge.
5. Define behavior for a successful external side effect whose billing RPC fails. Never automatically repeat the external tool merely to retry billing. Add a reconciliation/outbox path only after the canonical migration baseline is recovered.
6. Keep n8n as the existing executor. Add API and MCP only as trusted, tenant-scoped executor adapters selected from server-side registry configuration. The model must never choose endpoint URLs, protocols, secrets, or tenant connection IDs.
7. Reuse an existing deployed vault if one is proven. Otherwise, design the secret-reference and OAuth lifecycle only after identifying the actual authoritative store and recovering the canonical database migration sources. Never store raw credentials in tool definitions, workflow payloads, logs, or model context.
8. Keep API/MCP execution disabled until tenant isolation, approval, timeout, output schema, idempotency, revocation, redaction, and usage-metering tests pass.

## Next required decisions

- Confirm the billable unit and rate policy for tool/workflow execution.
- Confirm whether an accepted/uncertain external execution is chargeable immediately, held for reconciliation, or not charged until confirmed.
- Identify the authoritative deployed secret store for tenant-owned connector credentials (if it exists outside this repository).
- Recover the missing canonical database migration source set before any new credential-registry or reconciliation schema is proposed.

## Verification and change boundary

- Files inspected: dispatcher, AgentCore, app request path, runtime factory, billing service/contracts/API, billing migrations, n8n adapter, Supabase REST client, and dispatcher tests.
- Cloudflare inspection was read-only and limited to Worker inventory/settings; secret values were not retrieved.
- Neon inspection was read-only.
- No tests were run in this phase.
- No application source code changed.
- No database or migration changed.
- No n8n workflow changed or activated.
- No Cloudflare Worker changed or deployed.
- No PR merged and no default branch changed.
