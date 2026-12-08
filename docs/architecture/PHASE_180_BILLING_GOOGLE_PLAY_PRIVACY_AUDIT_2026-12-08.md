# Phase 180 — Billing, Google Play, and Account Deletion Audit

Date: 2026-12-08
Branch: `feat/dang-durable-runtime-wiring`
Pull request: #33 (Draft; not merged)

## Billing and subscription access

- User-facing billing endpoints authenticate the Supabase bearer token and verify organization membership before returning tenant subscription, usage, or ledger data.
- Usage metering uses a user-scoped RPC that derives the actor from `auth.uid()`, validates active membership, positive finite quantity, and idempotency, and writes usage/ledger changes transactionally.
- Pricing and plan state are server-authoritative; callers do not submit an authoritative price.
- Google Play purchase activation is restricted to verified owner/admin identities.
- Purchase verification checks the configured Android package, product ID, purchase token, current Google Play subscription state, expiry timestamp, and obfuscated organization account binding.
- Raw purchase tokens are used only for the outbound Google Play verification/acknowledgement calls. The persisted provider subscription reference is a SHA-256-derived opaque value rather than the raw token.
- Google OAuth credentials are obtained from the server-side service-account provider and are not returned by the API.

## Google Play RTDN

- RTDN is a separate endpoint authenticated by a Google OIDC bearer token with verified issuer, service-account email, and exact audience.
- Notification payloads are validated and bounded. The notification is not trusted as authoritative entitlement state.
- The processor verifies package name and existing organization binding, re-fetches the current subscription state from Google Play, and then calls the database event-application RPC.
- Event persistence includes publish-time ordering and idempotency to avoid stale notifications rolling back newer entitlement state.

## Account deletion request and worker

- User-facing deletion request/status endpoints authenticate the user token; SQL derives the subject from `auth.uid()` rather than accepting a caller-selected user ID.
- RLS restricts request reads/inserts to the subject. Authenticated users cannot directly update/delete request rows.
- The deletion worker is disabled unless an explicitly enabled executor is constructed by the operator.
- Execution performs preflight and a complete resource inventory before destructive steps. A blocked required resource stops deletion before the first destructive action.
- Each resource operation is bounded by the active lease/heartbeat and is verified against its inventory count before moving forward.
- Auth identity deletion occurs only after all resource outcomes verify. A two-phase finalizer and recovery path handle the crash window where Auth deletion succeeded but the terminal request status was not committed.
- Lease loss, failed safety checks, and resource errors do not silently mark the account as deleted.

## Findings

No confirmed billing tenant-isolation or account-deletion authorization bypass was identified in the reviewed source and migration contracts. No live purchase, notification, or deletion action was executed.

This is not a production certification: the live Google Play service-account configuration, Pub/Sub subscription, and production migration state were not inspected or changed.

## Evidence reviewed

- `apps/api/src/dang/billing/api.py`
- `apps/api/src/dang/billing/service.py`
- `apps/api/src/dang/billing/google_play.py`
- `apps/api/src/dang/billing/google_play_rtdn.py`
- `apps/api/src/dang/billing/google_play_rtdn_processor.py`
- `apps/api/src/dang/privacy/api.py`
- `apps/api/src/dang/privacy/worker.py`
- `apps/api/src/dang/privacy/runner.py`
- `apps/api/src/dang/privacy/finalizer.py`
- Billing, Google Play RTDN, and account deletion SQL migrations and their regression suites.

## Safety

No live purchase, RTDN event, deletion request, production database mutation, secret change, worker activation, deployment, or merge was performed.
