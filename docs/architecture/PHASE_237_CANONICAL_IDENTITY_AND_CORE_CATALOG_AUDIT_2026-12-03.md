# Phase 237 — Canonical Identity and Core Catalog Audit

Date: 2026-12-03
Repository: `ata205080-design/dang-core`
Branch: `feature/firebase-gemini-chat-first`

## Evidence source

Read-only PostgreSQL catalog queries against the canonical Supabase project. No schema, data, grant, policy, or migration changes were performed.

## Core baseline prerequisites

The source dependency scanner reports 11 relation prerequisites not created by the active feature migration stream:

- `public.agent_runs`
- `public.agents`
- `public.audit_events`
- `public.conversations`
- `public.knowledge_chunks`
- `public.knowledge_documents`
- `public.messages`
- `public.organization_members`
- `public.organizations`
- `public.profiles`
- `public.user_settings`

The canonical catalog contains all 11. Their column definitions, defaults, nullability, constraints, indexes, and policies were queried for baseline reconstruction. Three other canonical core tables (`departments`, `tool_registry`, `workflow_registry`) are feature-owned or otherwise supplied by the active migration chain, not part of the 11 missing prerequisites.

## Identity coupling

Ten foreign-key constraints across the 11 prerequisite tables reference `auth.users(id)`:

- `agent_runs.user_id`
- `agents.created_by`
- `audit_events.actor_user_id`
- `conversations.user_id`
- `knowledge_documents.created_by`
- `messages.user_id`
- `organization_members.user_id`
- `organizations.created_by`
- `profiles.id`
- `user_settings.user_id`

All these identity columns are PostgreSQL UUIDs. The membership key is currently unique on `(organization_id, user_id)`; membership role values are owner/admin/manager/operator/viewer and status values are active/suspended. There is no Firebase UID TEXT identity mapping in this canonical catalog evidence.

This confirms that Phase 227's Firebase UID TEXT contract cannot be implemented by changing only the chat adapter or by assuming current `auth.users` foreign keys accept Firebase UIDs. A coordinated identity migration or a carefully designed trusted mapping boundary is required across all dependent tables, RPCs, policies, and adapters. The exact approach must preserve user history and cross-tenant constraints.

## Existing authorization catalog

- All 14 public core tables report RLS enabled.
- `FORCE ROW LEVEL SECURITY` is false for those tables.
- `authenticated` has SELECT table privilege across the listed core tables.
- `service_role` has SELECT privilege and is expected to bypass RLS; server-side membership and authorization checks must therefore be enforced inside narrow RPCs/repositories.
- `anon` has SELECT table privilege on `conversations`, `messages`, `profiles`, and `user_settings`, while it does not have SELECT on the other listed core tables. Their existing RLS policies target `authenticated`, so the grants still represent unnecessary privilege surface and must be reconciled in the authoritative baseline and grants audit.

Existing policies call `private.is_org_member` and `private.has_org_role`, which currently derive identity from `auth.uid()`. Those helpers are suitable only when the database request carries the corresponding trusted Supabase identity. They cannot independently authenticate a Firebase UID passed in an HTTP body.

## Baseline reconstruction constraints

The authoritative baseline must account for:
1. Supabase-managed `auth.users` and `auth.uid()` dependencies without trying to create or replace the managed Auth schema.
2. The full canonical table columns, defaults, constraints, composite foreign keys, and indexes, not just table names.
3. RLS policy ordering after helper definitions.
4. Explicit least-privilege grants, including removal of unnecessary `anon` table privileges.
5. The Firebase-to-PostgreSQL trust boundary and user identity mapping decision before any identity schema changes.

## Gate

**Phase 237 read-only catalog and identity dependency audit: PASS.**
**Authoritative baseline reconstruction: IN PROGRESS / NOT READY.**
**Firebase UID identity migration: BLOCKED pending coordinated cross-layer design.**

No live changes, migration execution, deployment, or PR merge occurred.
