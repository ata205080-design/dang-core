# Phase 208 — Trusted Billing Metering and Canonical RTDN Status

Date: 2026-12-01  
Implementation branch: `feature/backend-architecture-alignment`  
Validated source commit: `005b12616fba412beae454ba97b77205feca9092`

## 1. Scope

This phase remediates the two concrete findings recorded in Phase 207:
- arbitrary client-declared usage could create organization charges;
- the Google Play RTDN SQL allowlist used `cancelled`, while the billing schema and Python enum use `canceled`.

The work is source-only. The canonical Supabase project was not queried or changed.

## 2. Client-declared usage path closed

- `POST /v1/billing/usage` now returns HTTP 410 Gone with an explicit message that client-declared usage is disabled.
- Removed the public request model and user-token route implementation. A caller cannot submit organization, quantity, unit, provider, model, or metadata to create a charge through this API.
- `BillingService.record_usage` is retained as an internal server-side operation and calls the RPC without a caller token. `SupabaseRestClient` then selects its server-held secret bearer.
- Added migration `20261201110000_dang_billing_trusted_usage_and_rtdn_status.sql`:
  - replaces `record_billing_usage` with a SECURITY DEFINER implementation using `search_path = pg_catalog`;
  - requires `auth.role() = 'service_role'`;
  - revokes execute from public, anon, and authenticated;
  - grants execute only to service_role;
  - retains server-side rate selection, subscription entitlement check, idempotency, and atomic usage-plus-ledger write.

The Python service is now a trusted server-only capability, not a public API. It is **not yet wired to a verified AgentCore telemetry producer**. No synthetic telemetry producer was introduced. Before charging real usage, a follow-up must bind each metering record to authoritative run/step/tool/model execution evidence, with tenant identity derived server-side and idempotency anchored to the durable execution event.

## 3. Google Play status normalized

The same migration replaces `apply_google_play_rtdn` and changes the accepted status spelling from `cancelled` to `canceled`, matching:
- the original `organization_subscriptions.status` check constraint;
- Python `SubscriptionStatus.CANCELED`.

The function remains service-role-only, uses `search_path = pg_catalog`, locks the linked subscription row, checks provider event replay and digest, and preserves publish-time ordering.

## 4. Regression coverage

- API tests submit forged quantities and metadata and assert HTTP 410, with no identity-provider call and no database RPC.
- A Python service test confirms the internal writer omits a user access token so the Supabase client uses its server-held credential.
- SQL metering test asserts authenticated role cannot call the RPC and service_role can still record, replay, and conflict-check usage.
- RTDN SQL test asserts legacy `cancelled` is rejected and canonical `canceled` is accepted and persisted.
- The Python Quality workflow now explicitly runs `supabase/tests/google_play_rtdn_ordering.sql`, which was previously absent from the workflow.

## 5. CI validation

On commit `005b12616fba412beae454ba97b77205feca9092`:

- Python Quality #3983 — **success**. Python tests, Ruff, full checked-in disposable PostgreSQL migration chain, billing usage authorization test, RTDN lifecycle and canonical cancellation ordering test, and account-deletion SQL tests passed.
- Durable Run PostgreSQL Contract #290 — **success**.
- Squid Egress Proxy Runtime #1443 — **success**.

No manual workflow rerun was triggered.

## 6. Boundaries and remaining work

- No canonical Supabase read/write or production migration.
- No Render deployment, worker activation, Redis change, or secret change.
- Public client-declared usage is closed.
- Internal server-side metering RPC is restricted to service_role.
- AgentCore telemetry-to-metering integration remains **not implemented** and must be completed before enabling billable usage.
- Google Play status spelling is aligned in the SQL RTDN contract.
- Seven authoritative historical baseline SQL sources remain missing. The 47 timestamped feature migrations plus those seven sources produce a 54-file complete-source requirement; disposable CI success does not prove canonical database equivalence.
- PR #7 remains open, Draft, unmerged, and based on `feature/dang-core-google-audio-integration`.

## 7. Outcome

- Client-originated arbitrary usage charging: **closed at API and database privilege boundaries**.
- Trusted internal metering write path: **implemented; telemetry producer integration pending**.
- RTDN cancellation status contract: **normalized to `canceled` and SQL-tested**.
- Python Quality, Durable Run PostgreSQL, and Squid runtime CI: **passed**.
- Production and canonical Supabase state: **unchanged**.
