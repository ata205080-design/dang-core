# Phase 64 — Idempotency Wall-Clock Lease Fencing

Date: 2026-11-29

## Scope

Harden the existing durable idempotency lifecycle against transaction delay and row-lock contention. Preserve the existing RPC signatures, accepted/uncertain quarantine semantics, tenant/fingerprint/token fencing, and service-role-only execution.

## Finding

The current idempotency RPCs fenced writes by tenant, idempotency key, payload fingerprint, lease token, and reserved status. However, expiry comparisons and lease timestamp updates used PostgreSQL `now()`, which is fixed at transaction start. A transaction delayed while waiting for a row lock could therefore evaluate expiry against stale transaction-start time.

This matters to:
- lease renewal,
- persisting an accepted external execution,
- terminal success/failure completion,
- and expired-reservation quarantine.

## Change

Added source-only migration `20261129170000_dang_idempotency_wall_clock_fencing.sql`.

It replaces the four existing RPC implementations while preserving their argument signatures:
1. `reserve_execution_idempotency`
2. `renew_execution_idempotency_lease`
3. `mark_execution_idempotency_accepted`
4. `complete_execution_idempotency`

All lease expiry and timestamp decisions use `clock_timestamp()`. Reservation locks the exact tenant/key row with `FOR UPDATE` before evaluating expiry. An expired reserved row is still quarantined as `accepted`/uncertain and returned as `in_progress`; it is never automatically reacquired or dispatched again. Accepted rows remain non-terminal and are not replayed as terminal success.

The migration reasserts service-role-only RPC grants and fails closed if the table or prior RPC signatures are missing.

## Regression coverage

Added `tests/test_idempotency_wall_clock_fencing_migration.py` with four contract checks. Its regex helper was reviewed and corrected to use valid Python raw-regex escapes:
- all four RPCs use wall-clock time rather than transaction-start time;
- reservation locks before expiry evaluation and never reclaims an expired key;
- renewal, accepted-state persistence, and terminal completion retain tenant/key/fingerprint/token/status/live-lease predicates;
- RPC signatures and service-role-only grants are preserved.

Added the new contract test and the related existing idempotency migration tests to the CI Ruff scope.

## Safety

- Migration source only; it has not been executed against Supabase or another database.
- No idempotency rows or other database data were modified.
- No n8n workflow, scheduler, Cloudflare/Neon configuration, payment setting, secret, deployment, or production setting was changed.
- No automatic retry or external side-effect replay path was introduced.

## Verification status

- GitHub file writes were fetched back and confirmed on the safe integration branch.
- Python tests, Ruff, and PostgreSQL migration execution have not been run in this environment.
- Recent GitHub Actions jobs continue to report `runner_id=0` with zero steps; this is not evidence that the source tests passed or failed.
- The strict canonical baseline source gate remains enabled. Seven historical baseline migration sources remain unavailable, blocking reproducible full database rollout.

## Gate

Phase 64 is source-updated but **not verified/frozen**. Required before freeze: recover the seven canonical baseline migrations, run the focused idempotency tests and full API suite, apply the migration only to an isolated PostgreSQL database after baseline recovery, validate concurrent lock/expiry scenarios, and obtain explicit approval before any production database change.
