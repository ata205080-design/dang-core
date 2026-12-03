# Phase 224 — Firebase and Database Identity Contract Gap (2026-12-03)

Repository: `ata205080-design/dang-core`
Branch: `feature/firebase-gemini-chat-first`
Reviewed head: `0dfc39496592f0d84c9790e6783e3f42f89f8393`

## Finding

**The current Firebase chat identity and existing Supabase database identity are not yet one production-ready contract.**

The chat path currently:
- Verifies a Firebase ID token and extracts the Firebase UID as a string.
- Creates `ChatPrincipal(user_id: str, organization_id: str, role: str)`.
- Uses `EnvironmentMembershipStub`, a server-side environment allow-list, to map Firebase UID to organization and role.
- Does not query `organization_members` or call `SupabaseIdentityProvider` for the Firebase chat request.

The existing Supabase identity path:
- `SupabaseIdentityProvider.authenticate_user()` parses `auth.users.id` as a Python `UUID`.
- `resolve_active_membership()` and `authenticate()` query `organization_members` using UUID `user_id` and UUID `organization_id`.
- Selects `organization_id,user_id,role,status` and requires an active membership.

The active feature SQL also contains UUID identity assumptions, including:
- `approval_requests.requester_id` and `approver_id` referencing `auth.users(id)`.
- Conversation and account-deletion user identity columns referencing `auth.users(id)`.
- Operation actor identity and durable-run actor parameters using UUID.
- Account-deletion RPCs accepting `p_user_id uuid`; durable-run RPCs accepting `p_actor_id uuid`.

Representative source files:
- `supabase/migrations/20261126180000_dang_tool_execution_persistence.sql`
- `supabase/migrations/20261126280000_dang_conversation_memory.sql`
- `supabase/migrations/20261126290000_dang_conversation_create_idempotency.sql`
- `supabase/migrations/20261127170000_dang_account_deletion_requests.sql`
- `supabase/migrations/20261129100000_dang_operation_ledger_transactional_outbox.sql`
- `supabase/migrations/20261130120000_dang_durable_run_identity.sql`
- `apps/api/src/dang/chat/auth.py`
- `apps/api/src/dang/integrations/supabase_identity.py`

## Why this blocks production membership resolution

A Firebase UID string cannot safely be cast to a Supabase Auth UUID. A client-supplied UUID, organization ID, or role cannot be trusted as an identity bridge. The current allow-list is explicitly temporary and does not provide database-backed revocation or live membership changes.

A production resolver must use one approved identity contract end-to-end. It must not silently map identities or allow the client to select a tenant/role without server-side membership verification.

## Contract options

### Option A — Firebase UID TEXT is the canonical user identity

This is consistent with the Firebase-first chat contract and the previously recorded clean-install target of TEXT Firebase UIDs.

Required work:
1. Define the authoritative user key as Firebase UID TEXT (bounded to 128 characters).
2. Make `profiles`, `organization_members`, and all actor/user attribution fields use the same canonical TEXT key.
3. Remove `auth.users(id)` foreign keys from application-owned identity relations where Firebase is the identity provider.
4. Convert SQL function parameters, return types, foreign keys, unique constraints, RLS helpers and account-deletion logic from UUID user IDs to TEXT.
5. Update Python identity models and persistence adapters from UUID to string for user identities, while keeping organization/run/document IDs UUID where their contracts require it.
6. Replace `EnvironmentMembershipStub` with a server-side database-backed membership resolver that reads the authoritative text-keyed membership relation.
7. Update all SQL fixtures, RLS tests, deletion tests, operation tests, and clean-install replay.
8. Verify Firebase UID revocation, organization removal, role changes and multi-tenant isolation.

This option requires a coordinated refactor of the feature migration chain and cannot be implemented as a local chat-only patch.

### Option B — Explicit Firebase-to-Supabase identity link

This option retains UUID user IDs in the current Supabase schema but requires a separate, verified identity-link lifecycle:
1. Provision a Supabase Auth user and a Firebase identity for the same human through an explicit trusted flow.
2. Store a unique Firebase UID TEXT to Supabase Auth UUID mapping in a server-owned relation.
3. Verify control of both identities before linking.
4. Prevent clients from creating, changing or deleting links.
5. Resolve Firebase UID to UUID server-side, then re-check active `organization_members` membership and role for every request.
6. Support unlink/relink, account deletion, identity collision, recovery and audit behavior.

This option is an explicit identity-link design, not a silent cast. It is not the same as a Firebase-UID-as-canonical schema.

## Current decision boundary

The clean-install target recorded for DANG Core is Firebase UID TEXT as `user_id`. The current SQL feature chain remains UUID-based and must be reconciled before the authoritative baseline or production membership resolver is generated.

No identity conversion, migration rewrite, new identity table, or live database change was performed in this phase.

## Acceptance criteria

- One canonical user identity type is declared for every API, SQL relation, RPC, RLS helper, worker and account-deletion path.
- No silent Firebase UID to UUID conversion exists.
- The database-backed membership resolver derives organization and role only from trusted server-side membership data.
- The client cannot choose or elevate `user_id`, `organization_id`, or role.
- Revocation and role changes take effect without redeploying environment allow-lists.
- All existing feature SQL and SQL contract tests pass after the identity refactor.
- Clean PostgreSQL 17 install and ordered feature replay pass from the approved baseline.

## Gate result

**Phase 224 identity audit: gap confirmed; production resolver blocked pending canonical identity alignment.**

The current chat allow-list remains a temporary first-slice mechanism. Do not mark Firebase chat as production tenant-authenticated until the database-backed identity contract and live membership revocation tests pass.
