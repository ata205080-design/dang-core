# Phase 236 — Core Catalog Dependency Audit

Date: 2026-12-03
Repository: `ata205080-design/dang-core`
Branch: `feature/firebase-gemini-chat-first`
Code head at audit start: `78e1b4ca2a8bf4b33dd0bf172ec37bdf26eaa5d5`

## Scope and method

Read-only PostgreSQL catalog queries were executed against the canonical Supabase project. The query inspected the 11 application relation prerequisites identified by the Phase 235 migration-source scanner. It returned columns, SQL types, defaults, nullability, constraints, RLS flags and policy definitions. No DDL, DML, privilege changes, migration, or deployment was executed.

## Eleven core relations confirmed in the live catalog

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

All eleven currently have RLS enabled. None currently has FORCE ROW LEVEL SECURITY enabled. This is a catalog observation, not a recommendation to force RLS blindly: the service-side execution model and any SECURITY DEFINER/service-role paths must be reviewed before changing this property.

## Identity and membership findings

The current core schema remains Supabase Auth UUID-oriented:
- `profiles.id` references `auth.users.id`.
- `organization_members.user_id` is UUID, references `auth.users.id`, and is unique with `organization_id`.
- Membership roles are constrained to `owner`, `admin`, `manager`, `operator`, `viewer`.
- Membership status currently supports only `active` and `suspended`.
- There is no Firebase UID text column in this membership contract.
- Organizations and resource identifiers remain UUIDs.

Therefore, the Phase 227 Firebase UID TEXT architecture is not yet implemented by the live database schema. A Firebase UID-to-Supabase UUID identity mapping or a coordinated identity migration remains necessary; adding a text column alone would not resolve existing foreign keys, RLS policies, helper functions, RPC arguments, or adapters.

## RLS and helper dependencies

Policies across these tables call:
- `private.is_org_member(uuid)`
- `private.has_org_role(uuid, text[])`

The helper functions exist in the canonical catalog and are SECURITY DEFINER with fixed `search_path = pg_catalog, public`. They evaluate membership using the Supabase Auth UUID identity and active membership. They are not Firebase UID-aware.

The current private schema grants USAGE to `authenticated`; `anon` and `service_role` do not have that schema USAGE. The helper functions grant EXECUTE to `authenticated`; `anon` and `service_role` do not have EXECUTE.

The clean-install baseline must create these helpers before policies that reference them, preserve the reviewed fixed search path and security semantics, and provide explicit narrow grants. The source-level gate now checks for the schema, helper definitions, SECURITY DEFINER, fixed search_path declaration, and authenticated EXECUTE grants. Semantic negative tests and exact helper body parity remain required before baseline approval.

## Material baseline gaps

The current reconstructed candidate is not an authoritative baseline. The catalog audit alone does not establish complete DDL parity. The authoritative artifact still needs reviewed definitions for:
- All columns, constraints, foreign keys, indexes, policies, triggers and grants for the eleven core relations.
- The remaining canonical core tables required by the baseline gate, including their dependency order.
- Required extensions and schema ownership.
- Global and schema-scoped default ACLs, including global PUBLIC function EXECUTE revocation.
- All helper function bodies and their dependency ordering.

## Gate

**Phase 236 read-only core catalog and identity audit: PASS.**
**Firebase UID membership implementation: BLOCKED / NOT IMPLEMENTED.**
**Authoritative clean-install baseline: NOT READY.**
**Full clean-install replay: NOT PERFORMED.**

No live database changes, migration execution, PR merge, or deployment occurred.


## Expanded identity and direct-grant audit

A second read-only catalog pass found nine public-table foreign keys to `auth.users(id)`:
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

There are nine FK constraints (the `profiles.id` and other identity columns are included in this list; the inventory contains ten table/column references when `profiles.id` is counted separately). The associated identity columns are UUID typed. Three catalog functions reference `auth.uid()`: `create_organization(text,text)`, `private.has_org_role(uuid,text[])`, and `private.is_org_member(uuid)`.

Effective table privileges were also checked separately from RLS:
- `anon` has effective SELECT/INSERT/UPDATE/DELETE table privileges on `conversations`, `messages`, `profiles`, and `user_settings`.
- `anon` has no effective CRUD table privileges on the other seven audited tables.
- RLS is enabled on all eleven tables, and the policies returned for these tables target `authenticated`; no anon policies were present in the inspected set. Therefore the observed grants do not by themselves prove anonymous row access, but they are broader than the intended least-privilege baseline and create a latent exposure if anon policies are added later.
- `authenticated` and `service_role` have effective CRUD grants on all eleven tables. This is the current live state, not a proposed future policy.

This is a concrete hardening item for the next access-model review. Do not revoke these live grants or alter the baseline until the direct Supabase client usage is inventoried and the server-mediated Firebase/RPC migration plan accounts for every current callsite.
