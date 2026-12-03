# Phase 242 — Firebase Membership Expand Replay and API Key Boundary

Date: 2026-12-03
Repository: `ata205080-design/dang-core`
Branch: `feature/firebase-gemini-chat-first`
Verified head: `086dd38028c0c72861e97dc9dd87c15f198d6051`

## Implemented

### Firebase identity and membership

- Added `public.firebase_users` as a private-to-server identity anchor keyed by Firebase UID TEXT (1–128 characters).
- Added nullable `organization_members.firebase_uid` while preserving the legacy UUID `user_id` relationship during the expand stage.
- Added an identity-presence check and partial unique index for organization/Firebase UID membership.
- Added a restrictive FK delete behavior so removing a Firebase identity cannot cascade-delete an organization membership row that may also retain a legacy UUID user.
- Authenticated Supabase clients cannot create or modify Firebase UID bindings through the legacy membership policies.
- Added fixed-search-path SECURITY DEFINER helpers for Firebase organization membership and role checks.
- Added `public.resolve_firebase_chat_membership(text, uuid)`, restricted to `service_role`. It checks the service-role JWT claim, UID shape, selected organization, active membership and active organization.
- Added `SupabaseFirebaseMembershipResolver` to the chat API. The request's organization UUID is only a selector; the resolver obtains the actual role from the database.
- Environment membership allow-list is allowed only in `development` or `test`; production uses the database resolver and has no environment fallback.

### Supabase API key boundary

`SupabaseRestClient` now distinguishes key formats:
- New opaque `sb_secret_*` keys are sent only in the `apikey` header.
- Legacy JWT-based service-role keys retain the bearer header for compatibility.
- User-scoped requests use the verified user access token in `Authorization` while retaining the server API key in `apikey`.

This matches Supabase's current key model: secret keys map to the `service_role` database role and must be sent as API keys, not as bearer JWTs. See Supabase API-key guidance: https://supabase.com/docs/guides/getting-started/api-keys and https://supabase.com/docs/guides/getting-started/migrating-to-new-api-keys.

### Disposable replay evidence

The new `Clean Install Baseline Candidate` workflow:
1. Creates disposable PostgreSQL 17 with pgvector and minimal Supabase Auth prerequisites.
2. Replays the non-authoritative baseline candidate.
3. Verifies 14 core tables, 48 RLS policies, 75 constraints, 48 indexes, 8 public/private baseline functions, 10 public triggers, effective grants, and default ACL behavior for `postgres` and `supabase_admin`.
4. Applies the Firebase UID membership expansion migration.
5. Runs SQL tests for active/suspended membership, wrong organization, inactive organization, role checks, service-role-only RPC execution, no direct Firebase identity table access, and restrictive identity deletion.

All five stages passed on the verified head.

## CI evidence on `086dd38028c0c72861e97dc9dd87c15f198d6051`

| Workflow | Run ID | Result |
|---|---:|---|
| Python Quality | 47169632662 | success |
| Clean Install Baseline Candidate | 47169632660 | success |
| Google Play RTDN Ordering SQL | 47169617796 | success |
| Squid Egress Proxy Runtime | 47169617848 | success |
| Durable Run PostgreSQL Contract | 47169632735 | success |

Python Quality reported:
- 1,220 tests passed.
- Ruff: all checks passed.
- 85 SQL contract tests passed.
- 59 application SECURITY DEFINER functions passed owner, fixed-search_path, anon/PUBLIC and effective-grant checks.
- 54 active timestamped feature SQL sources were inventoried.

## Remaining blockers — do not mark 80% or production-ready yet

1. The clean-install SQL remains a **candidate**, not the authoritative deployment baseline. Only the candidate plus the Firebase UID expansion migration has been replayed. All 54 active migrations have not yet been replayed together from a clean database.
2. Firebase membership provisioning and account linking are not implemented. The resolver can authorize an already-provisioned membership, but there is no user/admin workflow or narrow RPC to create, suspend, revoke, or link Firebase memberships.
3. The canonical project still has no Firebase identities in `auth.identities`; no UUID-to-Firebase UID backfill was performed.
4. Existing UUID references and `organizations.created_by` remain. Firebase-only organization creation and legacy account linking are not complete.
5. The migration has not been applied to the canonical database.

## Gate

**Phase 242 Firebase membership expand migration and disposable SQL contract: PASS.**
**Supabase secret-key header boundary and tests: PASS.**
**Authoritative clean-install baseline: NOT READY.**
**Full 54-migration clean replay: NOT PERFORMED.**
**Production Firebase membership lifecycle: BLOCKED.**

No canonical database mutation, migration application, PR merge, or deployment occurred.
