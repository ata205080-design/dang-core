# Phase 107 — User-Approved Tool Charging Policy

Date: 2026-11-29
Branch: `integration/dang-backend-safe-consolidation-2026-11-29`
Status: policy decision recorded; automatic billing is NOT enabled.

## Decision

The user approved charging only for a real external tool execution that creates an attributable service/platform cost. A failed result is not automatically billable merely because an attempt was made.

Bill exactly one `tool_execution` unit for each unique external execution when there is evidence that the execution incurred an attributable billable cost. Use the existing billing system and a deterministic tenant-scoped idempotency key. Do not charge twice for the same execution.

## Outcome matrix

| Path or outcome | User charge | Rule |
|---|---:|---|
| Invalid request, disabled tool, policy/guardrail rejection before dispatch | No | No external execution and no attributable service cost |
| Approval pending or declined before dispatch | No | No execution |
| Idempotency conflict or in-progress duplicate | No additional charge | No new execution |
| Completed idempotency replay | No additional charge | Return the prior result; do not execute or bill again |
| External execution succeeds and incurs attributable cost | One unit | One charge for the unique execution |
| External execution fails but evidence shows attributable cost was incurred | One unit | Failure does not erase a cost already incurred |
| External execution fails and no attributable cost was incurred | No | Do not bill merely for an unsuccessful attempt |
| External outcome is uncertain / response lost | Hold; no final charge yet | Reconcile evidence before charging; never replay the external action just to resolve billing |
| DANG internal failure before external dispatch | No | Internal failures are not user-billable |
| A genuinely new execution after a prior execution | One unit if attributable cost is incurred | New execution identity; separate charge |

## Evidence and reconciliation requirements

1. A billable event must be tied to the exact tenant, user, tool, execution identity, and external dispatch.
2. The system must distinguish a terminal external failure with attributable cost from a failure with no attributable cost.
3. Accepted/uncertain outcomes must remain pending until supported by reliable execution/cost evidence. No speculative debit.
4. Billing retries must reuse the same deterministic idempotency key and identical billing attributes.
5. A billing retry must never invoke the external tool again.
6. Do not pass the verified bearer token into `TrustedExecutionContext`, model context, executor payloads, logs, or traces.
7. Preserve the existing `BillingService.record_usage` and authenticated `record_billing_usage` RPC contract.
8. Do not introduce a guessed price. An active `tool_execution` rate, currency, and unit must be explicitly configured before automatic billing can be enabled.
9. Durable reconciliation is required for dispatch-to-billing gaps. The canonical migration baseline is still incomplete; do not invent or apply a new outbox migration until the original migration sources are recovered.

## Implementation gate

This approval authorizes implementation planning and source-level work consistent with this policy. It does NOT authorize:
- enabling automatic debits or charging real users;
- applying database migrations or changing production data/rates;
- activating or modifying n8n workflows;
- deploying Cloudflare Workers or production services;
- merging a PR or changing the default branch.

Automatic metering remains disabled until durable reconciliation, active rate configuration, and tests for success, cost-bearing failure, no-cost failure, accepted/uncertain, replay, duplicate, and cross-tenant isolation are verified.

## Change record

This phase records the user's policy decision only. No application code, tests, migration, database, rate catalog, n8n workflow, Cloudflare Worker, secret, deployment, PR merge, or default branch was changed.
