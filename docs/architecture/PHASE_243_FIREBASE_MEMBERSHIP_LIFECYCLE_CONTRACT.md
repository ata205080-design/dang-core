# Phase 243 — Firebase Membership Lifecycle: Implementation and Acceptance Record

Date: 2026-12-04
Repository: `ata205080-design/dang-core`
Branch: `feature/firebase-gemini-chat-first`
Implementation scope: Firebase membership provisioning, invitation lifecycle, role/status administration, and dual-proof legacy identity linking.

## Implemented

### Database boundary

Migrations: `supabase/migrations/20261204100000_dang_firebase_membership_lifecycle.sql`, `supabase/migrations/20261204170000_dang_firebase_membership_audit_read.sql`, , `supabase/migrations/20261204190000_dang_firebase_org_member_directory.sql`, and `supabase/migrations/20261204200000_dang_firebase_org_invite_directory.sql`

- Adds the optional one-to-one `firebase_users.supabase_user_id` mapping while preserving existing Supabase UUID references.
- Adds private challenge storage for five-minute, single-use identity-link ceremonies. Only SHA-256 hashes of random challenge tokens are stored.
- Adds private invitation storage. Only SHA-256 hashes of random invitation tokens are stored; invitation lifetime is capped at seven days.
- Adds an append-only membership event table for provisioning, invitation creation/acceptance/revocation, role changes, identity linking, suspension, reactivation, and revocation.
- Enables RLS and revokes direct table access for the membership audit, invitation, and identity-link challenge tables.

### Trusted RPCs

All lifecycle RPCs are `SECURITY DEFINER`, use a fixed empty search path, revoke execution from PUBLIC/anon/authenticated, and grant execution only to `service_role`.

- `provision_firebase_org_member`
- `set_firebase_org_member_role`
- `set_firebase_org_member_status`
- `create_firebase_org_invite`
- `accept_firebase_org_invite`
- `revoke_firebase_org_invite`
- `create_firebase_identity_link_challenge`
- `complete_firebase_identity_link`

Database invariants include:

- Actor UID is supplied only from a server-verified Firebase token and actor role is re-read inside each transaction.
- Organization rows are locked before membership mutation to serialize tenant-level administration.
- Admins cannot grant or administer owner/admin privileges; owners can manage admin roles.
- The last active owner cannot be suspended, revoked, or demoted.
- Revocation is terminal; a revoked UID cannot be reactivated.
- Invitation redemption is atomic and single-use; the invitation creator must still be an active authorized owner/admin at redemption.
- Identity linking requires proof of both identities in one short-lived ceremony, rejects conflicting one-to-one mappings and duplicate tenant memberships, and preserves legacy UUID references. Email is never used as identity-link proof.

### API routes

Module: `apps/api/src/dang/chat/membership_api.py`

- `POST /v1/organizations/{organization_id}/members`
- `PATCH /v1/organizations/{organization_id}/members/{firebase_uid}` — status
- `PATCH /v1/organizations/{organization_id}/members/{firebase_uid}/role`
- `POST /v1/organizations/{organization_id}/invites`
- `POST /v1/organizations/invitations/accept`
- `DELETE /v1/organizations/{organization_id}/invites/{invite_id}`
- `GET /v1/identity/link/status` — dual-proof check returning only whether the Firebase and Supabase identities are linked
- `POST /v1/identity/link/challenges` — Firebase bearer plus `X-Supabase-Access-Token`
- `POST /v1/identity/link/complete` — Firebase bearer plus one-time challenge
- `GET /v1/organizations/{organization_id}/members` — owner/admin-only Firebase member directory, bounded pagination (1–100 rows, offset capped at 10,000); unlinked legacy UUID rows are not exposed
- `GET /v1/organizations/{organization_id}/invites` — owner/admin-only invitation directory, bounded pagination; raw tokens and token hashes are never returned
- `GET /v1/organizations/{organization_id}/membership-audit` — owner/admin-only, bounded pagination (1–100 rows, offset capped at 10,000)

The lifecycle routes mount when the Firebase project is configured; they do not depend on the Gemini chat API key.

## Verification

- `supabase/tests/firebase_membership_lifecycle.sql`: provisioning idempotency, role hierarchy, last-owner protection, suspension/reactivation/revocation, invitation expiry/revocation/replay, dual-proof identity-link mapping, challenge expiry/replay, audit linkage, and RPC grants.
- `scripts/test_firebase_membership_concurrency.py`: two concurrent invitation acceptors; exactly one Firebase UID can win.
- `tests/test_firebase_membership_api.py`: Firebase/Supabase proof handling, identity-link status, verified actor binding, role/status/invite routes, directory APIs, oversized token rejection, and error mapping.
- `tests/test_chat_app_wiring.py`: lifecycle and membership-audit routes mount independently of Gemini chat credentials.
- `tests/test_firebase_membership_api.py`: member-directory, invitation-directory, and audit endpoint authorization, pagination bounds, and invalid database response handling.
- `tests/test_firebase_linked_session_middleware.py`: optional/required dual-token legacy session verification, narrow Firebase-native and liveness route exemptions, and fail-closed behavior.
- `tests/test_core_config.py`: strict parsing and startup preconditions for `DANG_FIREBASE_LINKED_SESSION_REQUIRED`.
- `supabase/tests/firebase_membership_lifecycle.sql`: owner/admin member-directory, invitation-directory, and audit access, non-admin denial, token-hash secrecy, pagination bounds, and service-role-only grants.
- Python Quality run `47391100414` on code commit `d31b0cea828aec89ab3c9f98233bdd7d3cff2497`: 1,261 Python tests passed, Ruff passed, 85 SQL contract tests passed, Firebase expansion/lifecycle/audit-read migrations and lifecycle contracts passed, invitation concurrency passed, all 69 SECURITY DEFINER ownership/search_path/ACL checks passed, and feature-table RLS/anon/PUBLIC privilege audit passed.
- Clean Install Baseline Candidate run `47391355822` on branch head `22b5901f03b212f7c84e1abafe103f042622461b` (documentation-only commit after the verified code): disposable candidate replay, schema parity, all three Firebase migrations, membership lifecycle/audit SQL tests, and concurrent invite redemption passed.

## Explicit non-goals and remaining gates

- No migration was applied to the canonical Supabase project.
- No PR merge or deployment was performed.
- The reconstructed catalog candidate remains disposable-only; the authoritative deployment baseline is still **NOT READY**.
- This phase links Firebase UID to the legacy Supabase UUID and binds organization memberships. An optional `X-Firebase-ID-Token` bridge verifies that the Firebase identity matches the Supabase bearer identity on legacy RLS-bound routes. `DANG_FIREBASE_LINKED_SESSION_REQUIRED=true` enables controlled enforcement after client rollout; it defaults to `false` and uses strict boolean parsing. Firebase-native chat, membership, invitation, identity-link, audit, and `/v1/health` liveness routes are exempt. Existing Agent, Conversation, Knowledge, Billing, Audio, Privacy, and Approval paths still use Supabase access tokens for their RLS-bound RPCs; no custom Supabase JWT is minted.
- Invitation email delivery and client UI are not included; the API returns the raw one-time invitation token once.
- Real Firebase Auth emulator and production-credential smoke tests remain separate acceptance gates.

## Status

**Phase 243 implementation and disposable-database verification: PASS.**
**Canonical database migration, merge, and deployment: NOT APPROVED.**
**Global Firebase-only adoption across existing APIs: FOLLOW-UP PHASE.**
**Authoritative clean-install deployment baseline: NOT READY.**
