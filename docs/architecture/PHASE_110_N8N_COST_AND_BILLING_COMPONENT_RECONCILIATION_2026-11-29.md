# Phase 110 — n8n Cost and Billing Component Reconciliation

Date: 2026-11-29
Branch: `integration/dang-backend-safe-consolidation-2026-11-29`
Status: read-only n8n inspection; no workflow changed, executed, or published.

## Why this inspection was performed

Phase 109 defined the trusted cost-evidence contract. Before designing anything new, inspect the existing n8n components to avoid duplicating work already present in the user's workflows.

## Inspected existing workflows

Read-only workflow details were retrieved for:
- `DANG — Tool Execution Gateway` — `WdeE1qxaue8yoHeR`
- `WF-065 Service Cost Manager` — `G9UHib4MBxKJToZC`
- `WF-084 Billing Engine` — `JYBhEm7jsR8k6FaM`
- `WF-085 Usage Billing` — `oLKfnzpQJBIkalSI`
- `WF-105 Cost & Usage Dashboard Data` — `A52zhCFw2OIvR54y`

All five were reported inactive and not published at inspection time. No execution was triggered.

## Findings

### 1. Tool Execution Gateway already provides execution evidence normalization

The existing gateway:
- validates contract version, request/trace/tenant/user IDs, trusted actor flags, tool identity/version, registry binding, workflow ID, idempotency key, and input object;
- invokes only the workflow ID supplied by the trusted Core registry;
- normalizes child workflow responses to `succeeded`, `failed`, or `accepted`;
- does not claim terminal success/failure when the child does not return explicit evidence.

This is useful execution-outcome evidence and must be preserved. It is not cost evidence: the normalized result contains status, result, execution ID, error code, and message, but no provider receipt, cost amount, billable quantity, or independently authenticated metering record.

### 2. WF-065 Service Cost Manager is a precheck, not a billing executor

The workflow:
- requires a verified tenant/user context and tenant-bound verified cost policy;
- checks estimated amount, currency, per-transaction limit, monthly remaining budget, and independent approval threshold;
- deliberately returns `executionAllowed: false`;
- explicitly does not call a payment provider, external provider, or ledger.

It is a cost-policy precheck and should not be mistaken for usage metering or a debit mechanism.

### 3. WF-084, WF-085, and WF-105 are scaffolds

Each inspected workflow identifies itself as `SCAFFOLD_ONLY`, says no external system was called, and reports `integrationReady: false`. They do not currently implement a trusted usage ledger, provider cost receipt verification, or durable reconciliation.

### 4. No need to create duplicate n8n components now

The existing Tool Execution Gateway should remain the central n8n execution evidence normalizer. WF-065 should remain a precheck-only component until a separately reviewed execution/charge path exists. WF-084/WF-085/WF-105 should be preserved as scaffolds and not activated or replaced as part of this phase.

## Architecture decision

Keep the billing authority in the existing backend BillingService and authenticated Supabase billing RPC. Keep n8n as orchestration and execution evidence normalization. Do not make n8n the authoritative ledger or let an n8n Code node choose a user's charge.

A future trusted cost-evidence source must be attached to the exact server-generated execution identity and independently verified before the backend requests a charge. An n8n execution ID or a normalized `failed`/ `succeeded` status is not, by itself, proof of attributable cost.

## Next safe work

1. Identify real providers/actions in the current registered workflows that return independently verifiable usage receipts or platform usage events.
2. Map each provider receipt to the internal execution identity without exposing user tokens or connector secrets.
3. Reconcile this evidence with the existing Supabase billing rate catalog and durable records, using read-only inspection first.
4. Recover the canonical migration source baseline before proposing any new persistence schema.
5. Keep all relevant workflows inactive until isolated no-side-effect tests and authorization tests pass.

## Change boundary

- Read-only n8n workflow detail inspection only.
- No workflow was edited, executed, activated, or published.
- No Supabase, Cloudflare, Neon, payment, credential, or production setting was changed.
- No application code, tests, migration, PR merge, or default branch was changed.
