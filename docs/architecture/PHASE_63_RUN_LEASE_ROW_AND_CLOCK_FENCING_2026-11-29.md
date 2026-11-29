# Phase 63 — Run Lease Row and Clock Fencing

Date: 2026-11-29

## Scope

Harden the existing recovery lease protocol against concurrent claim, renewal, release, and run-step writes. Preserve the existing architecture and keep database changes source-only.

## Findings

The run-step trigger originally checked whether a matching lease token existed and had not expired, but did not lock the lease row. A concurrent lease takeover could race with a step transition that had already passed the existence check.

The claim, renewal, release, and recovery-candidate discovery functions originally used PostgreSQL `now()` for expiry comparisons. Since `now()` is fixed at transaction start, a transaction delayed on row contention could evaluate a lease against a stale timestamp.

The recovery worker also needed to independently validate the acquired claim response against the requested run ID and configured worker ID, and require a non-null fencing token.

## Changes

1. `RecoveryWorker.run_once` requires the acquired lease to match the requested run ID, configured worker ID, and a non-null fencing token. A malformed response fails closed and is not released because it may refer to another worker's lease.
2. Added claim-response mismatch tests for run ID, worker ID, and a missing fencing token.
3. Added source-only migration `20261129160000_dang_run_lease_clock_and_row_fencing.sql`:
   - Locks the exact tenant/run lease row `FOR UPDATE` while validating a run-step transition.
   - Uses `clock_timestamp()` for lease expiry and heartbeat calculations in claim, renewal, release, step fencing, and advisory recovery-candidate discovery.
   - Preserves the existing RPC signatures and reasserts service-role-only grants.
   - Fails closed if expected baseline tables, RPCs, or the trigger are absent.
4. Added five migration contract tests covering wall-clock expiry, row locking, recovery discovery, RPC/privilege boundaries, and complete dollar-quoted function bodies.
5. Added the changed recovery source and tests to the CI Ruff scope.

## Source audit correction

The current migration source uses matching `$$` delimiters for all PL/pgSQL function bodies, including `public.list_recoverable_agent_runs`. The corresponding contract test asserts the complete opening and closing dollar-quoted body. This statement describes source inspection only; it is not evidence that PostgreSQL parsed or executed the migration.

## Safety and verification status

- Migration has not been executed against any database.
- No canonical Supabase project was modified.
- No n8n workflow, scheduler, Cloudflare/Neon configuration, payment setting, secret, or deployment was changed.
- Python tests, Ruff, and PostgreSQL migration execution have not been run in this environment.
- Prior GitHub Actions runs reported `runner_id=0` and zero job steps; those runs do not establish either test success or a code-level test failure.
- The strict canonical baseline source gate remains enabled. Seven missing historical migration sources still block a reproducible full database rollout.

## Gate

Phase 63 is source-updated but **not verified/frozen**. Required before freeze: recover the seven canonical baseline migrations, run the focused lease tests and full suite, apply the migration only in an isolated PostgreSQL environment after the baseline is reproducible, inspect concurrency behavior, and obtain explicit approval before any production database change.
