# Phase 58 — Run-Step Lease Handoff Fix

Date: 2026-11-29
Branch: `integration/dang-backend-safe-consolidation-2026-11-29`
Status: source prepared; not executed or deployed.

## Problem

The workflow-reference migration's `record_agent_run_step` upsert allowed updates only when the stored step lease token was null or equal to the incoming token. After worker A's lease expired and worker B legitimately claimed the run with a new token, B's valid update could be rejected because the persisted step still carried A's token.

## Change

Added forward-only migration:

`supabase/migrations/20261129140000_dang_run_step_lease_handoff.sql`

It replaces the existing `public.record_agent_run_step` RPC using the same 13-argument signature and preserves its payload validation, tenant-scoped run existence check, snapshots, workflow reference, attempt counter, timestamps, and terminal-success guard.

The upsert no longer compares the old token to the incoming token. It writes the incoming token when present, preserving the old token only for null-token staging. The existing BEFORE INSERT OR UPDATE trigger remains authoritative: the Phase47 trigger validates the NEW token against the currently active, unexpired `agent_run_leases` row. The migration preflight verifies the expected tables, RPC signature, trigger identity, and that the trigger is not disabled. The function remains service-role-only.

## Expected behavior

- Worker A with a live token can update its step.
- After A expires and B claims the run, B can update an unfinished step using B's current token.
- A's stale token is rejected by the database trigger after B takes ownership.
- Succeeded steps remain immutable through the upsert predicate.
- Initial pending staging and pending-to-pending staging remain compatible with the trigger's pending exception.

## Regression tests added

`tests/test_run_step_lease_handoff_migration.py` checks:
- old-token equality predicate is removed;
- incoming token can replace stored token;
- the active-lease trigger remains a prerequisite;
- service-role-only RPC ACL and succeeded-step guard remain.

These are source-contract tests only. They do not prove PostgreSQL trigger/upsert concurrency behavior.

## Safety and verification

- No migration was applied to Supabase.
- No live data, schema, RLS, or grants were changed.
- No n8n workflow, Cloudflare setting, Neon resource, secret, scheduler, or deployment was changed.
- No tests or disposable PostgreSQL replay were executed in this phase.
- The seven canonical baseline migrations remain missing; therefore the full ordered migration chain cannot yet be replayed safely.
- Do not deploy until the original baseline sources are recovered and the migration is replayed with regression tests in a disposable PostgreSQL/Supabase-compatible environment.

## Required runtime regression scenario

1. Create a run and claim it as worker A; record an unfinished step with token A.
2. Expire A's lease and claim as worker B; capture token B.
3. Update the same unfinished step with B and assert success and persisted token B.
4. Attempt an update with A and assert SQLSTATE 42501 from the active-lease trigger.
5. Mark a step succeeded with B; attempt a subsequent update with B and assert the terminal guard prevents mutation.
6. Verify pending-to-pending staging remains supported before a worker claims the run.
