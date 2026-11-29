# Phase 106 — Tool Execution Charging Policy Proposal

Date: 2026-11-29  
Branch: `integration/dang-backend-safe-consolidation-2026-11-29`  
Status: proposal only; no runtime or billing behavior changed.

## Recommended default policy

Charge one `tool_execution` unit for each **unique external dispatch attempt**, regardless of whether the external system returns success, terminal failure, or an accepted/uncertain outcome.

Use:
- category: `tool_execution`
- unit: `attempt`
- quantity: `1`
- one deterministic billing idempotency key per tenant-scoped tool execution

Do not additionally charge `workflow_execution` for the same n8n dispatch. This avoids double billing the same operation. A future independently billable workflow service would need a separate explicit product/rate rule.

## Charge decision matrix

| Execution path/outcome | Charge? | Reason |
|---|---:|---|
| Tool missing, disabled, policy denied, invalid arguments/version | No | External executor was never invoked |
| Approval required / awaiting approval | No | No external side effect has been attempted |
| Idempotency conflict | No | Request is rejected before execution |
| Existing execution still in progress | No additional charge | Original attempt owns the billable unit |
| Valid completed idempotency replay | No additional charge | Same execution; billing idempotency must return the original usage record |
| Executor returns succeeded | Yes, once | External dispatch occurred |
| Executor returns failed | Yes, once | External dispatch occurred; failure may still consume platform/provider resources |
| Executor returns accepted | Yes, once | External system accepted the operation |
| n8n POST becomes transport/HTTP/response-contract uncertain | Yes, once, subject to reconciliation | The POST may have reached n8n; automatic retry is already prohibited |

## Why charge on dispatch attempt rather than success

The n8n adapter performs an HTTP POST. Once the POST has been attempted, transport, HTTP, or response-contract failures are converted to `ExternalExecutionUncertain`, because the system cannot prove that the workflow did not start. Charging only on success would create a gap for real executions whose response was lost. Charging every user request, by contrast, would bill policy denials, approval waits, malformed inputs, and replay requests that did not start a new external operation.

This proposal measures DANG's platform execution unit. It does not claim that every external provider charges DANG for every failed attempt.

## Required safeguards before enabling

1. Preserve the existing `BillingService.record_usage` and authenticated `record_billing_usage` RPC contract.
2. Keep the caller's verified access token outside `TrustedExecutionContext`, executor payloads, logs, traces, and model context.
3. Derive a stable billing key from the tenant and exact idempotent execution identity; same execution must never produce a second ledger charge.
4. Do not retry the external executor to recover a billing failure.
5. Define durable billing-reconciliation behavior for the interval after external dispatch but before successful billing persistence. The current checked-in schema does not demonstrate a durable usage-outbox/reconciliation record, and the canonical migration baseline is still incomplete. Therefore, a simple best-effort call to the billing RPC is not sufficient for production enablement.
6. Establish an active `tool_execution / attempt` rate for every billable currency before enabling automatic metering. Do not invent prices or seed production rates in this phase.
7. Test successful, failed, accepted, uncertain, replay, in-progress, awaiting-approval, billing-RPC timeout, and cross-tenant idempotency scenarios.

## Current implementation findings

- `ToolDispatcher.dispatch` is the correct central point because it owns preflight, approvals, idempotency, external execution, and outcome classification.
- `N8nAdapter` converts any HTTP/transport/response-contract failure after POST attempt into `ExternalExecutionUncertain`.
- `BillingService.record_usage` already accepts category, quantity, unit, access token, and metadata; SQL enforces tenant membership and atomically writes usage plus ledger charge.
- The RPC's idempotency key is scoped by organization and rejects reuse with different usage attributes.
- The runtime factory currently does not inject a billing recorder into the dispatcher.
- No new vault, schema, rate, or background reconciliation mechanism is introduced by this proposal.

## Approval needed

Confirm or amend this policy before automatic charges are enabled:

**Recommended:** one `tool_execution` charge per unique external dispatch attempt, including failed and accepted/uncertain outcomes; no charge for preflight rejection, approval wait, or duplicate replay.

## Change boundary

No application code, tests, migration, database, rate catalog, n8n workflow, Cloudflare Worker, secret, deployment, PR merge, or default branch was changed. This document is a proposal, not a statement that automatic metering is implemented or enabled.
