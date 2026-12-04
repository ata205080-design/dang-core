# Phase 233 — Canonical Supabase Read-Only Parity and Privilege Audit

Date: 2026-12-03
Repository: `ata205080-design/dang-core`
Branch: `feature/firebase-gemini-chat-first`
Scope: read-only inspection of the linked DANG Supabase project and repository source.

## Safety

This phase used read-only project inventory and SELECT-only catalog queries. No SQL DDL/DML, migration, grant, revoke, deployment, or project setting was changed. The live project was not used as a test database.

## 1. Live project facts

- Project status: ACTIVE_HEALTHY.
- PostgreSQL engine: 17; reported server version 17.11.0.019.
- Public application tables returned by verbose table inventory: 14.
- All 14 listed public tables have RLS enabled.
- Applied migration ledger currently lists 7 entries, from:
  - `20261116100312_dang_initial_private_schema`
  - `20261116100324_dang_security_and_fk_index_hardening`
  - `20261116185828_dang_auto_create_profile_on_signup`
  - `20261126150525_dang_multitenant_core_v1`
  - `20261126150631_dang_rls_hardening_and_fk_delete_scope`
  - `20261126150925_dang_rls_tenant_scoping_and_rag_v1`
  - `20261126151030_dang_rls_policy_performance_and_fk_indexes`

The repository contains 53 active timestamped feature migrations. This is not proof of an accidental drift: the 53-migration feature lineage has not been applied to the canonical project and must remain unapplied until the baseline and release gates are approved. The seven live ledger entries are existing applied history and must not be rewritten or replaced.

## 2. Live public table inventory

The live project currently reports these 14 public tables, all with RLS enabled:

- `agent_runs`
- `agents`
- `audit_events`
- `conversations`
- `departments`
- `knowledge_chunks`
- `knowledge_documents`
- `messages`
- `organization_members`
- `organizations`
- `profiles`
- `tool_registry`
- `user_settings`
- `workflow_registry`

This confirms that the Phase 231 eleven application prerequisite candidates are not a complete list of all current public tables. `departments`, `tool_registry`, and `workflow_registry` also exist in the canonical schema and must be represented in a full schema parity artifact. The heuristic scanner only lists relations referenced as prerequisites by the active 53-migration stream; it is not intended to inventory every existing table.

## 3. Live RLS and direct privilege observations

Catalog inspection found:
- RLS enabled on all 14 listed public tables.
- RLS is not FORCE-enabled on those tables (`relforcerowsecurity = false`); PostgreSQL table owners and BYPASSRLS roles can bypass RLS, so privileged RPCs and service-role access must enforce their own tenant/actor checks.
- Policies returned for these tables target `authenticated`; no `anon` policy was listed.
- `anon` has direct table CRUD privileges on four legacy tables: `conversations`, `messages`, `profiles`, and `user_settings`.
- `anon` did not have direct table CRUD privileges on the other ten listed tables in the checked privilege set.
- `authenticated` has direct CRUD privileges on the listed tables.
- `public` schema USAGE is granted to `anon`, `authenticated`, and `service_role`.

The four legacy-table `anon` grants do not by themselves prove row disclosure: RLS is enabled and the inspected policies target `authenticated`, so there is no applicable permissive `anon` policy in the returned policy inventory. However, the grants unnecessarily expose those relations to the Data API surface and should be explicitly reviewed and revoked in the approved baseline/hardening plan. Keep RLS policy tests and direct privilege tests separate.

## 4. Default privileges — important baseline blocker

The live catalog contains schema-level default ACL entries for `public` with broad privileges for `anon`, `authenticated`, and `service_role` under both `postgres` and `supabase_admin` ownership contexts:
- Table defaults include all ordinary table privileges (SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES and TRIGGER).
- Function defaults include EXECUTE.
- Sequence defaults include usage/select/update privileges.

The active 53 feature migration files contain zero `ALTER DEFAULT PRIVILEGES` statements according to the source scanner. This does not mean default privileges are absent: the live project catalog proves default ACLs already exist.

The authoritative clean-install baseline must explicitly set least-privilege default ACLs for every relevant object owner and schema. This matches Supabase's current [Securing your API guidance](https://supabase.com/docs/guides/api/securing-your-api), which documents automatic default grants on existing projects and recommends revoking default table, function and sequence privileges from `anon`, `authenticated`, `service_role`, and `PUBLIC` where applicable. In particular:
- Revoke default table privileges from `anon`, `authenticated`, and `service_role`; then grant only the exact table privileges required by backend components.
- Revoke default function EXECUTE from `PUBLIC`, `anon`, `authenticated`, and `service_role`; grant execution narrowly by function and role.
- Revoke default sequence privileges from `anon`, `authenticated`, and `service_role`; define sequence privileges narrowly.
- Reapply explicit grants only after RLS, RPC and role-specific tests are in place.
- Verify effective ACLs after replay, not merely the text of GRANT/REVOKE statements.

No live default privilege was changed in this audit.

## 5. Extension facts

The live project has `vector 0.8.2` installed in schema `extensions`, and the `vector` type is present in that schema. Other installed extensions include `pgcrypto`, `pg_stat_statements`, `plpgsql`, `supabase_vault`, and `uuid-ossp`.

The active 53 feature migrations do not declare a `CREATE EXTENSION` statement. The separate deployment baseline and environment bootstrap contract must declare/verify the required extension prerequisites, especially `vector` and `pgcrypto`, without copying the entire platform's unrelated extension catalog.

## 6. Reconciliation required

Before an authoritative baseline can be authored:
1. Export a complete schema-only catalog snapshot from the canonical project: columns, types, defaults, generated/identity attributes, constraints, indexes, functions, overload signatures, triggers, policies, views, grants, default ACLs, ownership and Storage policies.
2. Compare all 14 live public tables against the intended baseline and the 53 active feature migrations, including the three tables not in the Phase 231 prerequisite list.
3. Identify which objects belong to the seven applied historical migrations and preserve their history as audit-only records.
4. Define least-privilege default ACLs for each owner/schema combination and explicit grants for all application tables and RPCs.
5. Verify the `vector` and `pgcrypto` platform prerequisites in a fresh disposable Supabase-compatible environment.
6. Replay the separate authoritative baseline followed by all 53 ordered feature migrations in a clean PostgreSQL 17 test database, then run catalog, RLS, effective-grant and tenant-isolation parity checks.

## 7. Supabase advisor findings (read-only)

Security advisor findings at 2026-12-03 16:42 UTC:
- One warning: `public.create_organization(text,text)` is SECURITY DEFINER and executable by `authenticated`.
- One warning: Supabase Auth leaked-password protection is disabled.

The SECURITY DEFINER finding was inspected with a read-only `pg_get_functiondef` query:
- Owner is `postgres`.
- `search_path` is fixed to `pg_catalog, public`.
- Function checks `auth.uid()` and raises an authentication-required exception when it is null.
- It creates the organization with `created_by = auth.uid()` and adds that same UID as owner.
- Effective EXECUTE is true for `authenticated` and `service_role`, false for `anon`.
- `anon` and `authenticated` do not have CREATE on the public schema.

This appears to be an intentionally exposed authenticated organization-creation RPC rather than an anonymous entry point. Keep it as an explicit reviewed exception in the function allowlist and retain tests for missing identity, spoofed actor, and owner assignment. The advisor warning is not silently suppressed.

The leaked-password-protection warning is an Auth configuration issue, not a SQL migration. It remains open for an explicit dashboard/configuration decision; no Auth setting was changed.

Performance advisor reported 21 unused indexes. This is informational only: the project is still at low usage and these indexes must not be dropped without workload evidence and query-plan review.

## Gate

**Phase 233 read-only canonical inventory: PASS.**
**Canonical schema-to-repository parity: IN PROGRESS.**
**Default privilege hardening design: REQUIRED.**
**Authoritative clean-install baseline: NOT READY.**

No live database changes were performed. No feature migration was applied. No PR was merged and no deployment occurred.
