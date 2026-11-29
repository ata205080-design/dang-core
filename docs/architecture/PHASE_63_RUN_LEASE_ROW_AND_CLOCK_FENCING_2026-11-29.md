# Phase 63 — Run Lease Row and Clock Fencing

Date: 2026-11-29

## Scope

Harden the existing recovery lease protocol against concurrent claim, renewal, release, and run-step writes. Preserve the current architecture and keep all database changes source-only.

## Findings

The run-step trigger checked whether a matching lease token existed and had not expired, but it did not lock the lease row. A concurrent lease takeover could therefore race with a step transition that had already passed the trigger's existence check.

The claim, renewal, and release RPCs also used PostgreSQL `now()` for expiry comparisons. Since `now()` is fixed at transaction start, a transaction delayed on row contention could evaluate a lease using a stale timestamp. In particular, a late renewal could be accepted after the lease had expired if no other worker had yet replaced its token.

A separate application-level gap existed in `RecoveryWorker.run_once`: it verified that an acquired claim had a token, but did not independently verify the returned run ID and worker ID. Runtime composition already bound the worker identity, but the worker itself now fails closed too.

## Changes

1. `RecoveryWorker.run_once` requires the acquired lease to match the requested run ID, configured worker ID, and a non-null fencing token. A malformed response is not released because it may refer to a different worker's lease.
2. Added claim-response mismatch tests for run ID, worker ID, and a missing fencing token.
3. Added source-only migration `20261129160000_dang_run_lease_clock_and_row_fencing.sql`:
   - Locks the exact tenant/run lease row `FOR UPDATE` while validating a run-step transition.
   - Uses `clock_timestamp()` for lease expiry and heartbeat calculations in claim, renewal, release, step fencing, and advisory recovery-candidate discovery.
   - Preserves the existing RPC signatures and reasserts service-role-only grants.
   - Fails closed if the expected baseline tables, RPCs, or trigger are absent.
4. Added three migration contract tests for wall-clock expiry, row locking, and RPC/privilege boundaries.
5. Added the changed recovery source and tests to the CI Ruff scope.

## Safety

- Migration has not been executed against any database.
- No canonical Supabase project was modified.
- No n8n workflow, scheduler, Cloudflare/Neon configuration, payment setting, secret, or deployment was changed.
- No retry or external action dispatch was added to the recovery worker.

## Follow-up source audit\n\nA post-implementation SQL syntax audit found that the `list_recoverable_agent_runs` function body used an incomplete `# Phase 63 — Run Lease Row and Clock Fencing

Date: 2026-11-29

## Scope

Harden the existing recovery lease protocol against concurrent claim, renewal, release, and run-step writes. Preserve the current architecture and keep all database changes source-only.

## Findings

The run-step trigger checked whether a matching lease token existed and had not expired, but it did not lock the lease row. A concurrent lease takeover could therefore race with a step transition that had already passed the trigger's existence check.

The claim, renewal, and release RPCs also used PostgreSQL `now()` for expiry comparisons. Since `now()` is fixed at transaction start, a transaction delayed on row contention could evaluate a lease using a stale timestamp. In particular, a late renewal could be accepted after the lease had expired if no other worker had yet replaced its token.

A separate application-level gap existed in `RecoveryWorker.run_once`: it verified that an acquired claim had a token, but did not independently verify the returned run ID and worker ID. Runtime composition already bound the worker identity, but the worker itself now fails closed too.

## Changes

1. `RecoveryWorker.run_once` requires the acquired lease to match the requested run ID, configured worker ID, and a non-null fencing token. A malformed response is not released because it may refer to a different worker's lease.
2. Added claim-response mismatch tests for run ID, worker ID, and a missing fencing token.
3. Added source-only migration `20261129160000_dang_run_lease_clock_and_row_fencing.sql`:
   - Locks the exact tenant/run lease row `FOR UPDATE` while validating a run-step transition.
   - Uses `clock_timestamp()` for lease expiry and heartbeat calculations in claim, renewal, release, step fencing, and advisory recovery-candidate discovery.
   - Preserves the existing RPC signatures and reasserts service-role-only grants.
   - Fails closed if the expected baseline tables, RPCs, or trigger are absent.
4. Added three migration contract tests for wall-clock expiry, row locking, and RPC/privilege boundaries.
5. Added the changed recovery source and tests to the CI Ruff scope.

## Safety

- Migration has not been executed against any database.
- No canonical Supabase project was modified.
- No n8n workflow, scheduler, Cloudflare/Neon configuration, payment setting, secret, or deployment was changed.
- No retry or external action dispatch was added to the recovery worker.

 delimiter while the other function bodies use `$`. The source migration was corrected to use a matching `$` delimiter, and a static contract test now guards the complete dollar-quoted function body. This is a source-only correction; the migration has not been executed against any database.\n\n## Verification status

- GitHub writes were fetched back and confirmed on the safe integration branch.
- Python tests, Ruff, and PostgreSQL migration execution have not been run in this environment.
- CI execution remains constrained by the observed GitHub Actions runner issue; prior runs had no runner and no job steps.
- The strict canonical baseline source gate remains enabled. Seven missing historical migration sources still block a reproducible full database rollout.

## Gate

Phase 63 is source-updated but **not verified/frozen**. Required before freeze: recover the seven canonical baseline migrations, run the focused lease tests and full suite, apply the migration only in isolated PostgreSQL after the baseline is reproducible, inspect concurrency behavior, and obtain explicit approval before any production database change.
