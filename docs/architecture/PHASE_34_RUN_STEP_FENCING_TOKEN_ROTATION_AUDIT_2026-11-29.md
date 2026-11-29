# Phase 34 — Run-Step Fencing Token Rotation Compatibility Audit
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope and safety
Read-only review of the run-step persistence SQL revisions:
- 20261126230000_dang_run_step_recovery.sql
- 20261126233000_dang_run_step_workflow_reference.sql
- 20261126240000_dang_atomic_run_leases.sql
- 20261128180000_dang_run_step_update_lease_fencing.sql

Also reviewed the Supabase adapter's `record_run_step` call contract and the recovery worker's lease-reclaim flow. No code or SQL changed; no migration applied; no tests executed.

## Finding: lease-token rotation can block legitimate recovery updates
The lease claim function creates a new fencing token when an expired run lease is reclaimed. This is correct: the previous worker must become stale.

However, the current `record_agent_run_step` upsert predicate in the workflow-reference migration permits an update only when the existing step has no lease token or its stored token equals the incoming token:

`agent_run_steps.lease_token IS NULL OR agent_run_steps.lease_token = excluded.lease_token`

When a prior worker has already persisted a step with token T1, its lease expires, and a recovery worker claims the run with token T2, T1 differs from T2. The upsert predicate rejects the row before the trigger can validate T2 against the currently active lease. The RPC returns false, so the new lease owner cannot persist the recovered step transition.

This can strand a step even when the recovery worker correctly owns the newly claimed lease. The predicate prevents stale T1 writes, but also prevents valid T2 takeover. The later trigger correctly checks the incoming token against the active database lease; the upsert predicate should be reconciled with that authoritative check rather than independently requiring equality with the old row token.

## Required invariant
- A stale worker token must never update a step after lease reclamation.
- A newly claimed active token must be allowed to take ownership of a non-terminal step.
- A terminal succeeded step must remain immutable.
- Every update, including transitions back to pending, must still pass the active-lease trigger.
- Tenant and run scope must remain bound to the composite keys.

## Safe repair design (not implemented)
1. Keep the database trigger as the authoritative check that NEW.lease_token matches an unexpired lease for the same organization and run.
2. Permit the current active lease owner to replace the previous step fencing token on a non-terminal row; do not accept a caller-supplied token based only on application validation.
3. Keep succeeded rows immutable and define explicit handling for failed/awaiting_approval states.
4. Add PostgreSQL tests:
   - T1 owns lease and writes running step.
   - T1 expires; T2 claims and rotates token.
   - T1 attempts update: trigger rejects.
   - T2 updates same non-terminal step: succeeds.
   - T2 cannot mutate succeeded step.
   - T2 cannot mutate another tenant's run.
   - expired T2 cannot write after a third owner claims.
5. Validate in a disposable database against the full authoritative migration chain before creating a forward-only repair migration.

## Additional compatibility note
The original seven canonical baseline migration SQL files are still absent from this repository. The repair must not be authored or applied until exact baseline provenance and migration replay are recovered. Do not edit historical migrations in place.

## Evidence boundary
This is a source-level SQL control-flow finding. No PostgreSQL test was run, and no claim is made that the source-only migrations are applied to the canonical Supabase project.
