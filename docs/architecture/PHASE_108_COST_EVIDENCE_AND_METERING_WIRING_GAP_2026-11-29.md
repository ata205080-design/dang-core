# Phase 108 — Cost Evidence and Metering Wiring Gap

Date: 2026-11-29
Branch: `integration/dang-backend-safe-consolidation-2026-11-29`
Status: source audit only; no application or infrastructure changes.

## Purpose

Check whether the user-approved Phase 107 policy can safely be implemented with the current tool execution and billing contracts:

> Charge one unit only when a unique real external tool execution has evidence of attributable service/platform cost. A failed result alone is not sufficient evidence.

## Verified source findings

### 1. Existing billing service is available but not wired into tool execution

- `apps/api/src/dang/billing/service.py` exposes `BillingService.record_usage`.
- It calls the existing `record_billing_usage` RPC using an explicit verified user access token.
- The RPC response includes usage record ID, ledger entry ID, amount, currency, and replay status.
- `apps/api/src/dang/core/runtime_factory.py` builds one `ToolDispatcher`, one `SupabaseExecutionPersistence`, and the existing `N8nAdapter`, but does not instantiate or inject `BillingService`.
- `apps/api/src/dang/core/agent.py` accepts `access_token` for knowledge search but does not pass it to the dispatcher.
- `apps/api/src/dang/app.py` already verifies the bearer token and passes it to AgentCore. This is the safe source for a short-lived explicit billing method argument; the token must not be added to `TrustedExecutionContext`, model context, executor payloads, logs, or traces.

### 2. Current executor contract cannot prove attributable cost

- `apps/api/src/dang/tools/adapters/n8n.py` validates only status (`accepted`, `succeeded`, `failed`), optional result, execution ID, error code, and message.
- The n8n response contract has no trusted cost evidence, billable-unit evidence, provider usage receipt, or cost attribution reference.
- A terminal `failed` response therefore cannot distinguish:
  - failure after a billable external service operation;
  - failure before any billable operation;
  - failure caused by the workflow itself without provider cost.
- An `accepted` response or transport/response-contract uncertainty cannot establish whether a billable operation occurred.
- A status value or free-form workflow message must not be treated as proof of cost.

### 3. Dispatcher is the correct integration boundary, but outcome evidence is not retained

- `apps/api/src/dang/tools/dispatcher.py` owns preflight, approvals, idempotency reservation/replay, executor invocation, and terminal/uncertain outcome classification.
- The dispatcher persists execution response state through `SupabaseExecutionPersistence`, but the current executor result contract does not include verified cost evidence.
- Charging in individual adapters or in AgentCore would create duplicate/inconsistent billing paths and miss replay/preflight guarantees.
- The dispatcher must remain the single charge-decision boundary after a trusted executor evidence contract exists.

### 4. Durable billing recovery and pricing remain gates

- The existing billing RPC is idempotent and atomically writes usage plus ledger charge, but a successful external side effect followed by a billing RPC failure still needs durable reconciliation.
- The canonical migration source set remains incomplete per the earlier reconciliation audit. Do not invent or apply an outbox/reconciliation migration.
- An active agreed `tool_execution` rate, unit, and currency must exist before automatic charges can be enabled. Do not infer a rate or currency from the phrase "one unit".

## Required next design

1. Define a trusted, machine-verifiable cost-evidence contract at the executor boundary. Evidence must identify the external execution and billable event and be bound to the tenant/tool/execution identity. Free-form status/message fields are insufficient.
2. Define evidence semantics for success, cost-bearing failure, no-cost failure, accepted, and uncertain outcomes.
3. Preserve the existing authenticated billing RPC and pass the verified token only as an explicit short-lived call argument.
4. Use one deterministic tenant-scoped billing idempotency key per unique billable execution. A replay must not create another usage or ledger row.
5. Persist evidence and billing reconciliation state durably before enabling automatic charging. Recover canonical migration sources first.
6. Establish the active rate/unit/currency and present user-visible usage limits before enabling debits.
7. Test cost-bearing failure versus no-cost failure, evidence tampering/mismatch, accepted/uncertain reconciliation, billing outage recovery, replay, and cross-tenant isolation.

## Decision

**Do not wire or enable automatic tool charging yet.** The current code cannot distinguish a cost-bearing failed execution from a no-cost failure, and it has no proven durable billing reconciliation path. Implementing a simple "charge on every dispatch" rule would contradict the user's approved policy.

This is a narrow evidence gap, not a reason to replace the existing billing system, n8n, Supabase, RAG, or security architecture.

## Change boundary

No application code, tests, migration, database, pricing catalog, n8n workflow, Cloudflare Worker, secret, deployment, PR merge, or default branch was changed. No test suite was run; this phase is a source-contract audit only.
