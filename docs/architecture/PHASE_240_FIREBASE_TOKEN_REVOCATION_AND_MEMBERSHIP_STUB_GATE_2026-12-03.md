# Phase 240 — Firebase Token Revocation and Membership Stub Gate

Date: 2026-12-03
Repository: `ata205080-design/dang-core`
Branch: `feature/firebase-gemini-chat-first`
Verified implementation head: `1169fcde4f011269f67973a7f8d002fae9a4a01d`

## Implemented

### Firebase token verification

`FirebaseTokenVerifier` now uses Firebase Admin SDK `verify_id_token` with `check_revoked=True` and a project-scoped Admin app.

The verifier:
- Verifies Firebase token signature, issuer, audience and expiry through the Admin SDK.
- Checks revocation and disabled-user state.
- Accepts only a non-empty, trimmed Firebase UID no longer than 128 characters.
- Returns HTTP 401 for invalid, expired, revoked or disabled-user tokens.
- Returns HTTP 503 when verification or revocation infrastructure is unavailable; it never falls back to signature-only verification.

The Admin app is initialized lazily using the configured Firebase project ID and the runtime's Application Default Credentials. Production credentials must include the Firebase Authentication permissions required to read user revocation/disabled state.

### Temporary membership stub hardening

The environment membership allow-list is now disabled by default. The chat route requires explicit `DANG_CHAT_ALLOW_ENVIRONMENT_MEMBERSHIPS=true` to use `DANG_CHAT_MEMBERSHIPS_JSON`. Without the explicit opt-in, app startup fails closed and states that a database-backed resolver is required.

This flag is a non-production testing escape hatch only. It does not satisfy the production membership requirement.

## Tests and CI

Verified on the implementation head:

| Workflow | Run ID | Result |
|---|---:|---|
| Python Quality | 47163769125 | success |
| Google Play RTDN Ordering SQL | 47163756138 | success |
| Durable Run PostgreSQL Contract | 47163769088 | success |
| Squid Egress Proxy Runtime | 47163769212 | success |

Python Quality reported:
- 1,204 tests passed.
- Ruff: all checks passed.
- 85 SQL contract tests passed.
- The 53 active migration inventory and clean-install dependency scanner completed.

## Remaining blockers

- `EnvironmentMembershipStub` is still wired when the explicit test-only flag is enabled.
- No DB-backed Firebase UID membership table or resolver has been implemented.
- No Firebase UID-aware membership RPC exists yet.
- The authoritative clean-install baseline remains NOT READY and has not been fully replay-tested.
- The staged UUID-to-TEXT identity migration remains a design plan; no identity data has been migrated.

## Gate

**Phase 240 Firebase token verification and revocation check: PASS.**
**Phase 240 environment membership stub default-deny gate: PASS.**
**Production Firebase membership resolution: BLOCKED / NOT IMPLEMENTED.**
**No live database changes, migrations, PR merge or deployment occurred.**
