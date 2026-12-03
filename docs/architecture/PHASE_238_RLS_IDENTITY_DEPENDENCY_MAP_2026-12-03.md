# Phase 238 — RLS Identity Dependency Map

Date: 2026-12-03
Repository: `ata205080-design/dang-core`
Branch: `feature/firebase-gemini-chat-first`
Audit type: read-only PostgreSQL catalog inspection

## Catalog counts

The canonical `pg_policies` inventory contains:
- 48 public-schema RLS policies across 14 tables.
- 18 policy expressions directly reference `auth.uid()`.
- 40 policy expressions reference `private.has_org_role` and/or `private.is_org_member`.
- The two helper functions themselves query `organization_members.user_id` as UUID and require `status = 'active'`.

The 18 direct `auth.uid()` policy expressions are concentrated in:
- `conversations` (four)
- `messages` (four)
- `organization_members` (one)
- `profiles` (four)
- `user_settings` (four)
- `agent_runs` (one)

The 40 helper-dependent expressions span organization, agent, knowledge, tool/workflow registry, audit, conversation, and membership tables. Some policies use both identity and membership helper checks.

A separate catalog function scan found three public/private functions with direct `auth.uid()` references:
- `create_organization(text,text)`
- `private.has_org_role(uuid,text[])`
- `private.is_org_member(uuid)`

## Migration impact

A Firebase UID TEXT migration cannot be isolated to `organization_members`. It must account for:
1. Ten public identity FK columns currently referencing `auth.users(id)` (including `profiles.id`).
2. Eighteen direct `auth.uid()` policy expressions.
3. Forty membership-helper policy expressions.
4. Three function bodies that depend on `auth.uid()`.
5. Role/status checks and all relevant RPC callsites.
6. Existing UUID user references in durable runs, conversations, messages, knowledge, audit, and organization ownership.

The current RLS policy layer is built for Supabase Auth JWT claims. A verified Firebase ID token cannot be substituted into these expressions. The approved Phase 227 architecture therefore needs a coordinated transition to a server-mediated identity and DB-verified membership boundary, with each tenant RPC revalidating Firebase UID and organization membership in the same transaction.

## Gate

**Phase 238 RLS identity dependency inventory: PASS.**
**Firebase UID migration implementation: NOT STARTED.**
**Production identity boundary: BLOCKED until schema, RPC, policy, adapter and negative-test changes are coordinated.**

No database changes were performed.


## Current API implementation gap

The current chat API code confirms the transition is not yet complete:
- `FirebaseTokenVerifier` has now been changed to use Firebase Admin SDK `verify_id_token(check_revoked=True)` with a project-scoped Admin app. Invalid, expired, revoked and disabled-user tokens are rejected; verifier infrastructure failures return HTTP 503 (fail closed). CI for this change is pending at the time of this document revision.
- `MembershipResolver` is only a protocol. The app still has `EnvironmentMembershipStub` using `DANG_CHAT_MEMBERSHIPS_JSON`, but it is now disabled by default.
- A new explicit `DANG_CHAT_ALLOW_ENVIRONMENT_MEMBERSHIPS=true` opt-in is required to mount the chat route with the static allow-list. This is for non-production testing only; startup fails closed when the Firebase chat route is configured without the opt-in or a future DB-backed resolver.
- The environment allow-list is server-side and does not trust organization/role from the HTTP request, but it is not a production membership source and does not provide DB-backed membership revocation or immediate role changes.
- The chat route does not yet obtain membership from the canonical database.

Remaining implementation sequence:
1. Define the canonical Firebase UID-to-organization membership data model only after the full UUID/FK/RLS inventory is reviewed.
2. Implement a DB-backed resolver that derives organization and role exclusively from the verified UID and active database membership.
3. Replace the environment stub in production wiring; no fallback to stale environment membership when DB lookup fails.
4. Implement narrow tenant RPCs that revalidate membership in-transaction, then add negative tests for no/inactive membership, spoofed org/role, cross-tenant resources and DB outage.
