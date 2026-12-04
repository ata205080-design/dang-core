# Phase 228 — Firebase Chat Membership Runtime Gap

Date: 2026-12-03
Repository: `ata205080-design/dang-core`
Branch: `feature/firebase-gemini-chat-first`
Reviewed head: `eb89a396d5ff2653223c75f253bf378054850102`

## Result

**The production Firebase chat membership resolver is not implemented.** The current runtime still wires `EnvironmentMembershipStub`; the existing Supabase identity provider cannot safely resolve Firebase UIDs because its membership key is UUID-based.

This phase records a source-backed runtime gap and blocks production tenant-authentication claims. It does not change application behavior or database state.

## Runtime wiring verified

In `apps/api/src/dang/app.py`:

- Firebase chat is mounted when `DANG_FIREBASE_PROJECT_ID` and a Gemini API key are configured.
- The app parses `DANG_CHAT_MEMBERSHIPS_JSON` into `EnvironmentMembershipStub`.
- That stub is injected into `build_chat_router`.
- The existing `SupabaseIdentityProvider` is separately constructed for other API paths; it is not passed to Firebase chat.
- Chat authorization therefore depends on a server environment allow-list, not live database membership.

In `apps/api/src/dang/chat/auth.py`:

- `FirebaseTokenVerifier` validates the Firebase token and extracts a bounded string UID.
- `MembershipResolver` is only a protocol.
- `EnvironmentMembershipStub` validates static UID-to-organization/role entries but has no database lookup, revocation, suspension refresh, or role-change visibility.

## Existing database contract verified

The current reconstructed catalog candidate and active feature SQL evidence show:

- `public.organization_members.user_id` is UUID and references `auth.users(id)`.
- `organization_members` has unique `(organization_id, user_id)`.
- Current roles are `owner`, `admin`, `manager`, `operator`, `viewer`.
- Current statuses evidenced in the candidate are `active` and `suspended`.
- Existing RLS helpers compare membership user IDs to `auth.uid()`.
- Existing Supabase identity adapters parse user IDs as Python UUIDs.

The reconstructed candidate is explicitly non-authoritative and must not be used as a deployment baseline. The authoritative clean-install baseline remains absent.

## Security and test evidence

Existing chat tests verify:

- Invalid Firebase tokens are rejected before Gemini.
- Users absent from the allow-list are rejected.
- Client-supplied organization and role fields are rejected.
- Malformed allow-list entries and duplicate JSON keys are rejected.
- Quota failure is fail-closed.

They do **not** prove:

- Database-backed membership resolution.
- Immediate membership revocation or role downgrade.
- Organization removal behavior without redeployment.
- Firebase UID to database-user identity binding.
- Tenant RPC revalidation under the trusted server DB identity.

## Why no resolver or migration is added in this phase

The recorded target contract is Firebase UID TEXT as canonical application user identity. The current schema, feature migrations, RPCs, RLS predicates, and adapters remain UUID/ `auth.uid()` oriented.

A direct cast is invalid. A local chat-only change would leave durable runs, conversation memory, approvals, audit attribution, account deletion, and other feature contracts inconsistent. A Firebase-to-Supabase UUID link table would be a different identity architecture and requires an explicit owner decision; it must not be silently substituted for the recorded TEXT target.

The new clean-install baseline is also `not_ready`. Adding an identity migration before reconciling the baseline and the full 53-migration feature chain would create an unsafe partial contract.

## Required implementation order

1. Complete the authoritative clean-install baseline dependency/object inventory.
2. Approve the canonical Firebase UID TEXT identity contract across all application-owned user and actor fields.
3. Define membership lifecycle and uniqueness: one active membership per organization/user pair, explicit role/status constraints, auditable transitions, and immediate revocation semantics.
4. Implement a database-backed membership repository and resolver using verified Firebase UID only; organization and role must come exclusively from current database rows.
5. Ensure every protected tenant RPC revalidates active membership in the same transaction, including when invoked with backend service credentials.
6. Convert dependent Python adapters, SQL columns, foreign keys, RPC parameters, RLS helpers, worker payloads, and account-deletion paths as one coordinated migration.
7. Add negative tests for invalid/revoked token, no/inactive membership, role downgrade, organization removal, spoofed actor/tenant/role, cross-tenant resource, DB outage, and stale durable-run actor/fencing.
8. Replay the approved baseline plus all feature migrations on a fresh disposable PostgreSQL 17 database and run all SQL and Python contract suites.

## Gate

- Runtime wiring audit: **PASS** (the active allow-list path is identified).
- Existing chat input/token/quota negative tests: **PASS** (limited to their tested scope).
- Database-backed Firebase membership: **BLOCKED**.
- Identity schema conversion: **BLOCKED**.
- Production tenant-authenticated Firebase chat: **NOT READY**.

No SQL migration was created or applied. No live database, deployment, worker, or PR merge was changed.
