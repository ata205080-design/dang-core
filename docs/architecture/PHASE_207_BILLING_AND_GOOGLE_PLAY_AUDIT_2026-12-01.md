# Phase 207 — Billing, Google Play Subscription, and RTDN Audit

Date: 2026-12-01  
Audited branch: `feature/backend-architecture-alignment`  
Audited source head: `d734c0655acbf45b844117c586e6e6ab7b3a33ea`  
Scope: source-level review of eight billing/Google Play migrations and six SQL contract tests, plus the Python billing and RTDN call paths. No billing code or database objects were changed in this phase.

## 1. Executive result

The billing foundation has an append-only ledger trigger, tenant-scoped RLS, idempotent usage/ledger writes, server-side rate lookup, and a Google Play lifecycle split between authenticated owner/admin purchase activation and service-role-only RTDN processing. RTDN re-fetches authoritative subscription state from Google Play and applies event ordering using Pub/Sub publish time under a subscription row lock.

Two follow-up issues were identified:

1. **Usage-charge integrity risk:** the public `POST /v1/billing/usage` endpoint accepts client-supplied quantity/category/unit/provider/model/metadata from any active organization member. It passes the same user access token to `record_billing_usage`, whose SECURITY DEFINER function is executable by `authenticated` and checks only active organization membership. The price is selected server-side, so users cannot set unit price, but a normal member can submit arbitrary positive quantities and create usage charges against the organization. This is not a pricing bypass; it is a usage-attestation/authorization weakness. Metering should be generated from trusted AgentCore execution telemetry and written through a service-role-only internal path, not accepted as arbitrary client-declared usage.
2. **Cancellation status contract mismatch:** the Python `SubscriptionStatus.CANCELED` value is `canceled` (one “l”), while the final RTDN ordering migration accepts `cancelled` (two “l”s). The RTDN processor passes `event.subscription_status.value` directly to SQL. The current verifier maps Google's CANCELED state to ACTIVE plus `cancel_at_period_end`, so this mismatch may not be exercised by that specific path today; nevertheless, the SQL/Python contract is inconsistent and needs a single canonical value plus a regression test.

## 2. Exact migrations inspected

1. `supabase/migrations/20261127090000_dang_billing_foundation.sql`
2. `supabase/migrations/20261127093000_dang_billing_usage_metering.sql`
3. `supabase/migrations/20261127120000_dang_google_play_subscription_lifecycle.sql`
4. `supabase/migrations/20261127130000_dang_google_play_rtdn_processing.sql`
5. `supabase/migrations/20261127140000_dang_google_play_purchase_cancellation.sql`
6. `supabase/migrations/20261127150000_dang_google_play_billing_admin_guard.sql`
7. `supabase/migrations/20261127151000_dang_billing_admin_helper_privileges.sql`
8. `supabase/migrations/20261128170000_dang_google_play_rtdn_ordering.sql`

SQL tests inspected:

- `supabase/tests/billing_foundation.sql`
- `supabase/tests/billing_usage_metering.sql`
- `supabase/tests/google_play_subscription_lifecycle.sql`
- `supabase/tests/google_play_subscription_rpc_contract.sql`
- `supabase/tests/google_play_rtdn_processing.sql`
- `supabase/tests/google_play_rtdn_ordering.sql`

Python call paths inspected:

- `apps/api/src/dang/billing/api.py`
- `apps/api/src/dang/billing/service.py`
- `apps/api/src/dang/billing/contracts.py`
- `apps/api/src/dang/billing/google_play.py`
- `apps/api/src/dang/billing/google_play_rtdn_api.py`
- `apps/api/src/dang/billing/google_play_rtdn_processor.py`

## 3. Billing foundation

- Subscription, usage, ledger, and provider-event records are tenant-linked.
- Usage and ledger idempotency keys are unique per organization.
- Ledger entries have a BEFORE UPDATE OR DELETE trigger that raises; the ledger remains append-only even for service_role.
- Billing tables enable RLS. Authenticated reads are scoped through active organization membership; service_role has the intended write path.
- Provider events are service-role controlled.
- Billing plan catalog reads expose only active plans.

## 4. Usage metering contract

The SQL function correctly validates positive finite quantity, bounded idempotency key, object metadata, entitled subscription, and an active rate matching category/unit/currency/provider/model. It calculates the amount using the database-owned rate and writes the usage record plus charge ledger entry in one transaction. Replays return the original records and changed payloads conflict.

However, `record_billing_usage` is SECURITY DEFINER, granted to `authenticated`, and only checks active organization membership. The public API endpoint authenticates membership but does not restrict role or derive quantity from trusted execution telemetry. A member can therefore submit a large but finite quantity and generate an organization charge. Existing SQL tests exercise metering under service_role and do not test whether an ordinary member can invoke the RPC to create a charge.

**Required next design:** remove the public client-declared usage path or restrict it to a trusted server workflow. The database write should be service-role-only, and the server should derive organization/user identity and measured quantity from verified AgentCore telemetry. If an administrative adjustment path is required, implement a separate owner/admin-approved audited operation; do not reuse usage metering.

## 5. Google Play subscription lifecycle

- Purchase activation is authenticated and guarded by active owner/admin membership in the database, not just the API.
- Product IDs map to active billing plans.
- Provider event identity, payload digest, organization binding, subscription identity, and replay conflict checks are persisted.
- Purchase cancellation is handled by the replacement activation RPC; subscription state and cancellation flags are updated together.
- The Google Play verifier checks package name, product ID, external account binding, purchase token, expiry, and acknowledgement state against the Developer API.
- Purchase tokens are used for outbound verification and are not persisted by the verifier.
- The purchase activation RPC is granted to authenticated users but requires owner/admin. The internal helper privilege migration revokes direct execution of the helper from public, anon, authenticated, and service_role; the security-definer caller remains the controlled path.

## 6. RTDN processing and ordering

- The RTDN endpoint authenticates Pub/Sub OIDC identity, bounds body size, validates the envelope, and does not acknowledge until processing completes.
- The processor resolves the existing organization binding, re-fetches authoritative Google Play state, then calls the SQL RPC with the service-role bearer.
- The SQL RTDN function is service-role-only.
- The final ordering migration locks the subscription row and compares `p_event_published_at` with `provider_state_event_at`. Older/equal events are recorded as ignored and do not overwrite newer state.
- Event replay is idempotent and checks organization and payload digest.
- The final SQL status allowlist contains `cancelled` while the Python enum uses `canceled`; normalize this contract and test cancellation explicitly.
- No live Google Play or Pub/Sub event was submitted in this audit; tests use disposable fixtures/mocks.

## 7. CI and baseline limits

The complete checked-in PostgreSQL migration/test sequence passed on source commit `5480329c25f3d363eb1cc019d7beca14f2f689e3` (Python Quality #3955 and #3956). Durable Run PostgreSQL Contract #276 and Squid Egress Proxy Runtime #1416 also passed.

The passing SQL tests validate the current source against the disposable PostgreSQL fixture. They do not prove the missing historical baseline is authentic or that the canonical Supabase catalog matches. No canonical Supabase query or mutation was performed.

## 8. Phase outcome

- Eight billing/Google Play migration sources: **audited**.
- Six related SQL tests: **audited**.
- Billing ledger append-only and server-rate calculation: **source-level contracts aligned**.
- Arbitrary client-declared usage charge risk: **confirmed; remediation pending**.
- Python/SQL cancellation spelling mismatch: **confirmed; normalization pending**.
- Live Google Play verification: **not performed**.
- Production DB and deployment: **unchanged**.

Next order:

1. Design and implement service-role-only metering from trusted server-side execution telemetry; remove or redesign the client-declared usage endpoint.
2. Normalize `canceled`/ `cancelled` across Python, SQL, and tests.
3. Add negative tests proving authenticated non-admins cannot create billing usage charges and RTDN cancellation events are accepted consistently.
4. Continue with account deletion lifecycle/resource adapter audit.
5. Keep PR #7 open, Draft, unmerged, and based on `feature/dang-core-google-audio-integration`. Keep the seven missing baseline SQL files as a hard release blocker.
