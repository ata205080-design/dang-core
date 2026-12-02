# Phase 218 — Independent Clean-Install Baseline Design

Date: 2026-12-02  
Repository: `ata205080-design/dang-core`  
Branch: `feature/backend-architecture-alignment`  
Reviewed head before this document: `eb42ea95ac64f70d2afe87c4fe6fc5cd3f384688`

## Decision and scope

This phase records the accepted direction for the new-install database baseline. It supersedes the earlier recovery-first recommendation in the migration reconciliation notes and Phase 217. The seven historical migration SQL files are **not a prerequisite for this work**.

The seven versions remain recorded in the canonical Supabase migration ledger for audit history only. They are excluded from the active feature-migration inventory, the new-install baseline, and future feature-migration dependency ordering. Do not recover, recreate, rename, replay, or delete those historical entries as part of this work.

The canonical Supabase project `xxcofgrqofonjqrckkze` remains untouched. This phase is design and source inspection only: no DDL, data writes, migration execution, deployment, or worker activation.

## Current repository facts

At reviewed head `eb42ea9`, the development branch contains **52 timestamped SQL feature migrations** under `supabase/migrations/`. The directory listing was read from the exact branch ref; the count excludes its README.

The current manifest at `docs/database/baseline-migrations.json` already:
- records the seven legacy applied versions under `legacy_applied_history`;
- leaves `active_baseline` empty;
- declares `deployment_baseline.status = not_ready`;
- labels the generated catalog candidate as non-authoritative and disposable-only.

The strict checker in `apps/api/src/dang/database/migration_baseline.py` correctly refuses to declare deployment readiness while the deployment baseline is not marked ready. Its current `active_baseline` source lookup is migration-directory based and will need a separate baseline-artifact contract if the baseline is kept outside the feature migration directory.

## Critical deployment-path constraint

The new clean-install baseline must **not** be placed in `supabase/migrations/` as an ordinary timestamped migration.

Reason: the canonical project already has later-version legacy entries in its Supabase migration ledger. If a new earlier timestamped baseline were added to the ordinary migration directory, a future `supabase db push` could interpret it as a missing migration on the existing canonical project and attempt to execute it against already-created tables. If the baseline were timestamped after the feature migrations, a clean install would instead run dependent feature migrations before their required core tables and functions exist.

Therefore the design target is a **separate, explicit clean-install bootstrap artifact and runner**, outside the normal feature-migration directory. The runner must be opt-in and must refuse a non-empty or already-initialized target unless its recorded baseline identity and checksum match the expected artifact. The normal timestamped feature migrations remain in `supabase/migrations/` and are applied after bootstrap on a new installation.

The exact bootstrap runner, marker/ledger location, and Supabase CLI orchestration are implementation decisions for a later phase; they must be specified and tested before any baseline SQL is created.

## Baseline contract inventory

The generated file `supabase/reconstructed_baseline/catalog_candidate_2026-11-28.sql` is used only as a **non-authoritative object inventory and comparison aid**. It is not to be copied wholesale, renamed, moved into migrations, or treated as an approved schema.

Its 14 observed core application tables provide an initial inventory to reconcile against current application contracts and feature-migration dependencies:

1. `agent_runs`
2. `agents`
3. `audit_events`
4. `conversations`
5. `departments`
6. `knowledge_chunks`
7. `knowledge_documents`
8. `messages`
9. `organization_members`
10. `organizations`
11. `profiles`
12. `tool_registry`
13. `user_settings`
14. `workflow_registry`

The baseline contract must explicitly cover, where required by current code and downstream migrations:
- primary/unique/check constraints and tenant-scoped composite foreign keys;
- supporting indexes, including the pgvector index contract;
- tenant membership and role helper functions;
- updated-at and membership-identity triggers;
- profile creation behavior for authenticated users, if retained by the approved signup contract;
- RLS enabled by default for application tables, with reviewed per-operation policies;
- explicit least-privilege table, sequence, schema, and function grants;
- function owners and fixed search paths for SECURITY DEFINER functions;
- required Supabase-managed prerequisites.

The baseline must not create or own Supabase-managed `auth.users`, the `auth` schema, platform roles (`anon`, `authenticated`, `service_role`), or platform-managed schemas. A disposable PostgreSQL 17 test harness may provision compatible roles, `auth.users`, and `auth.uid()` as test prerequisites, clearly separated from application baseline SQL.

## Security review requirements

The catalog candidate is known to omit table grants and ALTER DEFAULT PRIVILEGES and contains a warning that the live project had broad TRUNCATE grants. Consequently:
- do not copy its grants or default privileges;
- do not grant TRUNCATE to `anon` or `authenticated`;
- do not use broad default privileges as a shortcut;
- enumerate grants explicitly and test effective privileges for anon, authenticated, and service_role;
- verify every RLS policy for tenant isolation and operation-specific access;
- ensure privileged functions have fixed search paths, narrowly granted EXECUTE, and explicit ownership;
- verify that no client role can bypass server-side writes, approvals, audit, idempotency, or lease fencing.

## Known downstream dependencies to map

Source inspection confirms that the first feature migration (`20261126180000_dang_tool_execution_persistence.sql`) depends on pre-existing `public.agent_runs`, `public.organizations`, `auth.users`, and `private.has_org_role(...)`. Later durable-run identity/resume migrations depend on `agent_runs`, `organization_members`, the checkpoint/lease contracts introduced by earlier feature migrations, and the `extensions.digest` capability.

This is only an initial dependency sample, not a complete dependency graph. Before drafting the baseline, the next phase must scan all 52 feature migrations and the Python application contracts to enumerate every referenced table, column, function, extension, role, trigger, and policy prerequisite.

## Required validation gates

A baseline cannot be marked ready until all of the following are evidenced:

1. A reviewed object/dependency matrix maps every baseline object to an approved current application contract or a downstream migration dependency.
2. The bootstrap artifact is separate from `supabase/migrations/`, has a stable version and SHA-256 identity, and has a safe one-time application contract.
3. A clean PostgreSQL 17/Supabase-compatible disposable database is provisioned with only documented platform prerequisites.
4. The bootstrap runs successfully from empty state and records its identity/checksum.
5. All 52 feature migrations apply in timestamp order after bootstrap.
6. All SQL contract suites pass, including RLS/tenant isolation, grants, approval, idempotency, leases, durable-run suspension/resume, billing, account deletion, and recovery.
7. A second bootstrap attempt is safely rejected or verified as an exact no-op; a mismatched checksum or partially initialized schema fails closed.
8. The strict baseline checker validates the separate artifact and runner contract and remains non-zero until all required evidence is present.
9. The canonical project remains unchanged unless the owner separately authorizes a specific production migration plan.

## Phase sequence

- **Phase 218 — Design decision:** complete in this document; no SQL or runtime changes.
- **Phase 219 — Contract and dependency inventory:** inspect all 52 feature migrations and current application code; produce the complete object matrix.
- **Phase 220 — Bootstrap contract and runner design:** define the external baseline path, checksum marker, target preflight, failure/rollback semantics, and clean-install orchestration.
- **Phase 221 — Baseline SQL implementation:** create a new authoritative baseline from reviewed contracts, not by copying the catalog candidate.
- **Phase 222 — PostgreSQL 17 replay:** apply bootstrap plus all feature migrations to disposable databases and run the complete SQL test suite.
- **Phase 223 — Strict gate and freeze:** update the manifest/checker only after evidence is complete; retain `not_ready` until then.

## Gate result

**Design direction accepted; implementation is not yet ready.** The seven historical SQL files are no longer a blocker for the new-install baseline work. The baseline itself, complete dependency map, bootstrap runner, and PostgreSQL 17 replay remain outstanding.

No canonical Supabase operation, production migration, deployment, merge, or manual CI rerun was performed in this phase.
