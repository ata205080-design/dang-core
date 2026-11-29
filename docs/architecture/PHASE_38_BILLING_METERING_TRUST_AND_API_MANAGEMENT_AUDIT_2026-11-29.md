# Phase 38 — Billing Usage Trust Boundary and API Management Surface Audit
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope and safety
Read-only inspection of the billing API/service and source migrations for usage metering, billing foundation, Google Play owner/admin enforcement, plus the existing Phase 16 canonical-schema status.

No code, SQL, database, provider configuration, secrets, CI, n8n, Cloudflare, or production resource was changed. No tests were executed and no migration was applied.

## 1. Billing code is present; canonical live persistence remains unverified
The repository contains plan, subscription, usage, ledger, Google Play purchase verification, and RTDN code and migration sources. The previous read-only canonical Supabase audit recorded only the seven baseline migrations as applied; the billing migration set is not in that live ledger and its tables are not in the live public schema inventory.

Therefore this phase reviews source behavior only. It does not claim the billing persistence is active in the canonical project. Preserve the existing billing code and migrations; do not apply or recreate them as part of this audit.

## 2. Usage endpoint currently accepts client-authored metering quantities
`POST /v1/billing/usage` accepts an authenticated organization member and a request body containing category, quantity, unit, provider, model, and metadata. The API verifies membership and forwards those values to `BillingService.record_usage`.

The source SQL function `record_billing_usage` checks membership, subscription entitlement, matching server-defined rate, finite positive quantity, and idempotency, then atomically writes usage and ledger entries. It does not derive the measured quantity from a trusted server-side execution event, nor does it require the caller to be an owner/admin or a trusted service identity.

Consequently, if this endpoint is exposed to ordinary tenant members, a member can submit arbitrary positive usage quantities for a valid category/unit/rate and create a charge. Idempotency prevents duplicate/conflicting reuse of a key; it does not establish that the claimed usage actually occurred.

This is a metering trust-boundary issue, not a flaw in the append-only ledger or the rate lookup.

## 3. Safe correction direction
Do not simply add an owner/admin check: that would still let an authorized admin invent usage quantities and would not establish actual consumption.

Preferred architecture:
- Internal server-side metering events are emitted by trusted Agent Core, tool execution, RAG/storage, and provider adapters.
- Event actor and tenant are derived from verified execution context, not caller-supplied JSON.
- Server-side event types are allowlisted and mapped to authoritative categories/units.
- Quantity is measured by the component that performed the work (tokens, executions, bytes, seconds, etc.).
- Each event has stable source identity and idempotency binding to run/step/provider event.
- Client-facing billing APIs remain read-only for plans, subscriptions, usage summaries and ledger history.
- Any manual credit/adjustment uses a separate owner/admin-controlled audited financial operation, never the generic usage endpoint.

Before implementation, decide whether `/v1/billing/usage` is strictly internal or intentionally a customer-reported metric. If internal, remove it from public client exposure and require a server-only trusted ingestion contract. If customer-reported values are intentionally supported, label them separately and do not treat them as authoritative billable usage without verification.

## 4. Other billing controls observed in source
- Billing SQL uses an organization membership check, active entitled subscription, authoritative unit-rate lookup, idempotency, and atomic usage+ledger writes.
- Ledger mutation is rejected by a trigger.
- Google Play subscription changes have an owner/admin role guard in API and SQL.
- Google Play purchase activation is verified server-side before applying subscription state.
- These are source-level controls only; production readiness still depends on recovering/applying the exact migration chain through the approved process and configuring provider credentials/products/RTDN.

## 5. API Management remains a separate missing capability
The inspected API routers expose Agent Run, approvals, billing, knowledge and privacy. No dedicated API-key lifecycle surface was found for:
- issuing/revoking/rotating tenant API keys;
- one-way secret hashing and key-prefix lookup;
- per-key scopes and resource restrictions;
- per-key quotas/rate limits;
- usage analytics and last-used metadata;
- webhook subscription management and signing-secret rotation.

Do not reuse the n8n gateway shared secret or Cloudflare HMAC secret as customer API keys. API keys need their own tenant-bound lifecycle and must resolve to the same trusted identity/authorization context as existing Supabase-authenticated requests.

## 6. Next safe steps
1. Keep all current billing migrations and financial logic untouched.
2. Confirm the intended trust model for usage ingestion and classify the endpoint as internal or customer-reported.
3. Add a server-authenticated metering event contract after durable Agent Run/Step identity is available.
4. Add tests proving clients cannot forge billable quantities or another tenant's usage.
5. Design API-key management only after the trusted identity and quota/metering contracts are stable.
6. Reconcile the missing canonical billing migration status separately; no live migration without explicit approval.

## Outcome
The most important new finding is that the usage metering source endpoint trusts authenticated client-supplied quantities. It should not be treated as authoritative billable metering until the event source is moved behind trusted server execution. The API Management lifecycle is also not implemented in the inspected backend source. Existing financial code and schema sources were preserved without modification.
