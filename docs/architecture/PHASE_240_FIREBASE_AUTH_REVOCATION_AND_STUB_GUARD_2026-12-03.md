# Phase 240 — Firebase Auth Revocation and Non-Production Membership Stub Guard

Date: 2026-12-03
Repository: `ata205080-design/dang-core`
Branch: `feature/firebase-gemini-chat-first`
Verified code head: `1169fcde4f011269f67973a7f8d002fae9a4a01d`

## Implemented

### Firebase token verification

- Replaced the previous Firebase token verification path with Firebase Admin SDK `verify_id_token`.
- Revocation checking is explicitly enabled with `check_revoked=True`.
- Invalid, expired, revoked, and disabled-user tokens are rejected as authentication failures.
- Firebase Admin / credential / network verification failures are mapped to a dedicated unavailable error and HTTP 503; the route fails closed and does not call Gemini.
- The Firebase Admin app is project-scoped and lazily initialized.
- UID remains opaque trimmed TEXT, maximum 128 characters.

### Environment membership stub safety

- Added `DANG_CHAT_ALLOW_ENVIRONMENT_MEMBERSHIPS`, default `false`.
- Firebase chat startup refuses the environment allow-list unless the explicit opt-in is set.
- Added `DANG_ENVIRONMENT` with allowed values `development`, `test`, `staging`, and `production`, default `production`.
- Even with the explicit stub opt-in, startup rejects the environment membership stub in staging or production.
- The current production path therefore fails closed until a database-backed membership resolver is implemented and wired.

### Tests

- Token verification asserts revocation checks are enabled.
- Invalid, revoked, and disabled token cases are covered.
- Firebase verification infrastructure failure is covered and returns HTTP 503.
- Chat API verifies that an unavailable Firebase verifier prevents Gemini execution.
- App wiring verifies that the environment membership stub is disabled by default and cannot be enabled in production.
- Test-only membership stub use explicitly sets the runtime environment to `test`.

## CI evidence

All required workflows passed on `1169fcde4f011269f67973a7f8d002fae9a4a01d`:

| Workflow | Run ID | Result |
|---|---:|---|
| Python Quality | 47163769125 | success |
| Google Play RTDN Ordering SQL | 47163756138 | success |
| Squid Egress Proxy Runtime | 47163769212 | success |
| Durable Run PostgreSQL Contract | 47163769088 | success |

Python Quality reported:
- 1,204 tests passed.
- Ruff: all checks passed.
- 85 SQL contract tests passed.
- 11 baseline prerequisite relations remain identified.
- 74 active-migration source occurrences of `auth.uid()` were inventoried.

## Remaining blocker

The environment allow-list is now development/test-only, but there is not yet a database-backed Firebase membership resolver. The chat feature must not be enabled in production until the membership schema, verified-UID resolver, tenant selection semantics, and in-transaction RPC membership checks are implemented and tested.

## Gate

**Phase 240 Firebase token revocation and non-production stub guard: PASS.**
**Production Firebase chat membership: BLOCKED pending database-backed resolver and RPC authorization.**
**Authoritative clean-install baseline: NOT READY.**

No live database changes, migrations, deployments, or PR merge were performed.
