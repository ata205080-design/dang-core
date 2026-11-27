# DANG Billing Foundation

## Scope

Billing is an isolated bounded context. It does not replace Agent Core, RAG, Planner, Guardrails, Loop, Executor, n8n, identity, or existing RBAC contracts. This foundation is additive and is not enabled by default.

## Components

- **Plan catalog:** versionable commercial plans, currencies, billing intervals, included quotas, and feature entitlements.
- **Subscription lifecycle:** pending, trialing, active, past due, grace period, suspended, canceled, and expired.
- **Usage metering:** model input/output, tool execution, memory storage, knowledge storage, workflow execution, and compute. Every event is tenant-scoped and idempotent.
- **Ledger:** append-only charge, payment, refund, credit, and adjustment entries using integer minor currency units.
- **Provider events:** unique provider event IDs and payload digests for idempotent webhook processing. Raw payment credentials and purchase tokens must never be stored here.
- **Provider adapters:** Google Play is the initial mobile-store adapter target; future web providers remain replaceable.

## Google Play verification boundary

The Android client submits a purchase token to DANG. A trusted backend adapter must verify the token with the Google Play Developer API, validate package/product/organization mapping, persist the provider event idempotently, and only then update subscription state. Client-reported purchase success never grants entitlements. Real verification is intentionally not wired until package name, Play Console products, service-account credentials, and Android application are configured.

## Financial invariants

1. DANG remains the source of truth for organization entitlements and its own ledger.
2. Provider events are deduplicated by `(provider, provider_event_id)`.
3. Usage is deduplicated by `(organization_id, idempotency_key)`.
4. Store amounts as integer minor currency units; never use binary floating point for money.
5. Keep provider payloads minimal; store a digest, not raw tokens or payment credentials.
6. Do not grant access from an unverified webhook or client callback.
7. Provider charges and DANG's supplier invoices are separate flows. Google Play collects customer payments; it does not automatically pay model, hosting, storage, or automation vendors.
8. Supplier auto-pay requires separately configured vendor accounts/payment methods and budget controls. No supplier payment is triggered by this module.

## Rollout gates

- Apply the migration only to a disposable database first; do not apply it to canonical Supabase until baseline migration reconciliation, full-chain validation, backup/PITR, and explicit production approval.
- Add authenticated server endpoints only after identity/authorization and billing-admin permissions are designed against the established RBAC contract.
- Implement Google Play Developer API verification and RTDN handling before enabling purchase UI.
- Add pricing, tax/VAT, invoice issuance, refund/reconciliation, dunning, and budget/usage enforcement before commercial launch.
- Configure supplier auto-pay independently and require per-provider spending caps and alerts.

This commit provides schema and domain contracts only. It does not activate billing, process real payments, change existing API routes, or deploy anything.
