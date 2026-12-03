# Phase 239 — Firebase UID Migration: Expand / Migrate / Contract Plan

Date: 2026-12-03
Repository: `ata205080-design/dang-core`
Branch: `feature/firebase-gemini-chat-first`
Status: design and source-level planning only

## Governing decision

Preserve Phase 227's server-mediated Firebase identity boundary:
- Verify Firebase ID token in the API.
- Extract Firebase UID as opaque TEXT, max 128 characters.
- Never accept UID, organization, or role from the request body as trusted identity.
- Resolve organization membership from PostgreSQL.
- Use backend-only Supabase service credentials.
- Revalidate active membership and role inside each tenant RPC transaction.
- Do not pass Firebase ID tokens to PostgREST as Supabase access tokens.
- Do not mint custom Supabase JWTs for this path.

Resource identifiers such as organization, agent, document, conversation, and run IDs remain UUIDs. Identity subjects and actor IDs are TEXT.

## Canonical dependencies established

The catalog audit identifies:
- 10 identity foreign keys to `auth.users(id)`, all UUID-based.
- 18 RLS policy expressions directly using `auth.uid()`.
- 40 policy expressions calling `private.has_org_role` and/or `private.is_org_member`.
- 3 catalog function bodies directly using `auth.uid()`.
- 11 application relations that must exist before the active feature migration chain.
- Current `organization_members` uniqueness is `(organization_id, user_id)`; role values are owner/admin/manager/operator/viewer; statuses are active/suspended.

Current identity FKs:
`agent_runs.user_id`, `agents.created_by`, `audit_events.actor_user_id`, `conversations.user_id`, `knowledge_documents.created_by`, `messages.user_id`, `organization_members.user_id`, `organizations.created_by`, `profiles.id`, and `user_settings.user_id`.

## Migration strategy

Use an expand / migrate / contract sequence. Do not perform an in-place UUID-to-TEXT cast and do not drop `auth.users` foreign keys before a verified identity mapping exists.

### 0. Preflight and data-preservation gate

- Determine the authoritative source that links each existing Supabase UUID user to a verified Firebase UID.
- Prove uniqueness in both directions and produce a count of mapped, unmapped, and conflicting identities.
- Never infer a Firebase UID from email, display name, or other mutable profile attributes.
- If a legacy account has no verified Firebase link, retain its legacy UUID reference and keep the row inaccessible to the new Firebase principal until an explicit account-linking flow completes.
- Capture row counts and referential-integrity checks for every affected table.

### 1. Expand

- Add a dedicated application identity anchor keyed by Firebase UID TEXT, with strict non-empty/trimmed/length checks and lifecycle timestamps.
- Add nullable Firebase UID actor/reference columns alongside existing UUID references for the ten affected identity relationships.
- Add indexes and foreign keys to the new identity anchor only after its key and lifecycle contract is reviewed.
- Add a unique membership constraint on `(organization_id, firebase_uid)`; preserve existing role and active/suspended lifecycle checks.
- Keep existing UUID columns and legacy RLS policies intact during this stage.
- Do not add any client-writable identity or membership endpoint.

### 2. Migrate and dual-verify

- Populate Firebase identity rows only from verified token/account-link evidence.
- Backfill new Firebase UID references only where the mapping is unambiguous.
- Add an API repository that accepts only a UID returned by the Firebase verifier.
- Replace the environment membership allow-list with a DB-backed membership resolver.
- Implement narrow server RPCs that accept the verified Firebase UID and resource UUIDs; each RPC re-reads active membership and role inside its transaction.
- Add negative tests for unknown UID, inactive/suspended membership, role downgrade, spoofed UID/org/role, cross-tenant resource IDs, DB outage, and service-role forged actor parameters.
- Keep the old Supabase identity adapter isolated until all its callers have an explicit migration path.

### 3. Switch trust boundary

- Route all tenant-scoped reads/writes through narrow API/repository/RPC methods.
- Ensure service-role RPCs do not rely on RLS to identify the end user; service_role bypasses RLS.
- Revoke direct `anon` and `authenticated` table privileges only after the complete direct-callsite inventory and replacement tests pass.
- Keep RLS enabled as defense in depth; do not claim it enforces Firebase end-user identity by itself.
- Remove environment allow-list fallback. Any DB membership lookup failure is fail-closed.

### 4. Contract

- Only after all rows are mapped or explicitly retained as legacy records, remove obsolete UUID identity columns and `auth.users` foreign keys from the application-owned schema.
- Rename Firebase UID columns to the final canonical actor/user column names, or retain explicit `firebase_uid` naming consistently.
- Remove superseded `auth.uid()`-dependent policies/functions after proving no active code path depends on Supabase Auth.
- Preserve audit history, durable run ownership, and organization/member referential integrity.
- Keep resource UUIDs unchanged.

## Rollback

- Before contract, rollback means disabling the Firebase-specific code path and returning to the old UUID columns; never delete the legacy UUID values during expand/migrate.
- After contract, rollback requires a tested reverse mapping and backup/restore plan. Contract is therefore a separate approval gate and cannot be combined with the initial migration.
- No irreversible operation is permitted until mapping coverage, restore rehearsal, and production acceptance tests pass.

## Immediate blockers

1. Authoritative clean-install baseline is still not approved or replay-tested.
2. The complete identity-link source for existing `auth.users` UUIDs has not been established.
3. Direct table callsites and their caller identity have not been fully inventoried.
4. Firebase membership schema and RPC signatures have not yet been implemented.
5. Durable-run and all other actor-bearing persistence adapters still require cross-layer compatibility work.

## Gate

**Phase 239 staged migration plan: PASS as a design artifact.**
**Firebase identity implementation: NOT STARTED.**
**Authoritative clean-install baseline: NOT READY.**
**No live database changes or data migration performed.**
