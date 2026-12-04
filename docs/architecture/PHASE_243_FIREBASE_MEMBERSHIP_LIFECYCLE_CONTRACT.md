# Phase 243 — Firebase Membership Lifecycle Implementation Contract

Status: implementation contract only; no runtime behavior or database has been changed by this document.

## Objective

Replace the development/test-only `DANG_CHAT_MEMBERSHIPS_JSON` membership stub with a complete, database-backed lifecycle for Firebase-authenticated organization members. The Firebase UID is an external identity principal; it is not an organization membership by itself.

## Current verified foundation

- Firebase ID tokens are verified server-side with revocation checks.
- Chat authorization resolves the active membership for the selected organization through `public.resolve_firebase_chat_membership(text, uuid)`.
- The resolver is granted to `service_role` only and returns only active membership in an active organization.
- `public.firebase_users` anchors Firebase UIDs.
- `public.organization_members.firebase_uid` is nullable for legacy Supabase-authenticated rows, with a partial unique index on (organization_id, firebase_uid).
- Authenticated clients are explicitly prevented by the current membership RLS policies from creating or changing Firebase UID bindings.
- No automatic link between Firebase UID and a Supabase Auth UUID is performed.

## Required lifecycle operations

### 1. Provision an invitation-backed member

Input: verified Firebase UID, organization selector, invitation credential, and any permitted profile fields.

Server requirements:
- Verify Firebase ID token and reject revoked/disabled users.
- Validate and consume the invitation through the authoritative server-side invitation workflow.
- Derive organization and permitted role from the invitation; never accept a client-selected role.
- Require the organization to be active.
- Insert the UID anchor and membership in one database transaction.
- Enforce unique (organization_id, firebase_uid) and return the existing membership on a safe idempotent retry only when all immutable invitation constraints still match.
- Never grant owner through an ordinary invite.

### 2. Administrator-managed provisioning

- Require a verified caller and resolve the caller's active membership in the target organization.
- Permit only owner/admin to invite or provision roles allowed by the role hierarchy.
- Prevent an administrator from creating an owner or escalating their own role.
- Record actor, target, organization, reason, timestamp, and correlation/idempotency key in a trusted audit event.
- Do not expose service-role credentials or direct table writes to clients.

### 3. Suspend / reactivate / revoke

- Only an authorized active organization owner/admin may perform permitted membership state transitions.
- Prevent self-escalation and prevent removal/demotion of the last active owner.
- Suspension/revocation must immediately make the chat membership resolver deny access.
- Preserve audit history; do not hard-delete the Firebase identity anchor when membership history references it.
- Revoke active sessions/tokens only through supported Firebase Admin operations where policy requires it; database membership revocation remains the authorization source of truth.

### 4. Link a legacy Supabase account

- Require proof of control of both identities in one short-lived, single-use linking ceremony.
- Do not link based only on matching email addresses.
- Enforce uniqueness and transactionality; reject if either identity is already linked incompatibly.
- Preserve the existing UUID identity and historical ownership references.
- Log the actor, both identity references (without tokens), outcome, and timestamp.

## API and database boundaries

- Client may send an organization selector and invitation/linking proof; it may never submit an authoritative role, membership status, owner UID, or arbitrary Firebase UID for another person.
- Every mutation must be a narrowly scoped server endpoint calling a dedicated database RPC.
- Mutation RPCs must be `SECURITY DEFINER` only where necessary, use an empty or fixed safe search_path, validate all inputs, and be executable only by `service_role`.
- The server must authorize the acting principal before calling a mutation RPC. The RPC must independently enforce invariants that can be checked transactionally (active organization, allowed state transition, uniqueness, last-owner protection).
- All multi-row operations must be atomic.
- Use explicit idempotency keys for invitation redemption and administrator mutations.
- Never apply this contract directly to the canonical/production database as part of implementation or tests.

## Required tests before considering the lifecycle complete

1. Valid invite creates exactly one active membership and Firebase UID anchor.
2. Replaying the same invite/request is safe and does not create duplicates.
3. Expired, revoked, malformed, or wrong-organization invite is denied.
4. Client-supplied role escalation and owner assignment are denied.
5. Non-admin, inactive admin, and cross-tenant administrator requests are denied.
6. Suspend/revoke immediately causes chat membership resolution to deny.
7. Reactivation follows explicit policy and cannot bypass invite or admin checks.
8. Last active owner cannot be removed, suspended, or demoted.
9. Duplicate Firebase UID membership in one organization is rejected.
10. Linking requires proof of both identities; email equality alone is insufficient.
11. Concurrent redemption/provisioning remains atomic and idempotent.
12. Audit events cannot be forged or edited by ordinary clients.
13. All cases run against disposable PostgreSQL and Firebase Auth emulator/fakes; no live project credentials or production data.

## Exit criteria

- Provision, invite redemption, linking, suspension, reactivation, and revocation are implemented.
- API and RPC tests cover all cases above, including concurrency.
- Clean-install migration replay and security/grant checks pass on a disposable database.
- Production configuration rejects the environment membership stub and requires the shared quota backend.
- Documentation and CI evidence point to the exact tested commit.
- No merge, deploy, or canonical database migration occurs without explicit approval.

## Explicit non-goals

This phase does not change Firebase Authentication providers, Firestore rules, App Check, Storage, the chat streaming contract, or the existing legacy Supabase identity model. It does not activate Firebase Storage or any paid Google service.
