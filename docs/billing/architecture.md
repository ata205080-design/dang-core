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

## Usage metering API

`POST /v1/billing/usage` requires a Supabase bearer token and organization ID. The API resolves the caller's active membership through the existing identity provider; the client cannot supply a unit price or currency. The authenticated RPC selects the applicable active rate, requires an entitled subscription, and writes the usage record and matching append-only ledger charge in one database transaction. Replays return the original usage and ledger IDs; reusing the idempotency key with changed usage data is rejected. Rates and billing plans are provisioned only by trusted server/service-role operations.

## Google Play verification boundary

A server-side Google Play subscriptionsv2 verifier is implemented. It checks the configured Android package, requested product line item, subscription state, and expiry time. It uses a short-lived OAuth access token supplied by an injected provider and returns a digest-based event identifier; it does not persist or log purchase tokens. An optional `google_play` dependency provides service-account OAuth token refresh.

The authenticated purchase activation endpoint is implemented at `POST /v1/billing/google-play/purchases`. It is restricted to organization owners and admins, verifies the purchase server-side, checks the obfuscated organization account binding, and persists the verified subscription idempotently. The account-binding endpoint is `GET /v1/billing/google-play/account-binding/{organization_id}`. RTDN has a separate authenticated receiver and ordered event processor that re-fetches authoritative Google Play state before applying changes. A client callback alone never grants entitlements. Production enablement still requires deployment-specific package/product mapping, service-account and Pub/Sub OIDC configuration, canonical schema reconciliation, and sandbox end-to-end verification.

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

- Apply the migrations only to a disposable database first; do not apply them to canonical Supabase until baseline migration reconciliation, full-chain validation, backup/PITR, and explicit production approval.
- The usage-recording endpoint is mounted in the API. Configure and provision billing rates/subscriptions before accepting production usage events.
- Verify purchase activation, organization/account binding, RTDN authentication and ordered processing, subscription reconciliation, and provider-event persistence in a disposable database and Google Play sandbox before enabling production purchase UI.
- Add plan administration, subscription management, invoices, tax/VAT, refunds/reconciliation, dunning, and budget/usage enforcement before commercial launch.
- Configure supplier auto-pay independently and require per-provider spending caps and alerts.

The billing API exposes server-priced usage recording, subscription and ledger reads, Google Play account binding, and owner/admin purchase activation. The RTDN receiver and ordered processor are implemented. Their production configuration and real provider end-to-end behavior remain unverified. No production migration, real-money payment, or deployment has been executed.
