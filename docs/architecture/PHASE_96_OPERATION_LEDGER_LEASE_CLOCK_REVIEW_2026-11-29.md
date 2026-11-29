# Phase 96 — Operation Ledger Lease Clock Review

Date: 2026-11-29

## Scope

Read-only review of the open draft pull request `#4` (transactional operation ledger and outbox). This phase records a lease-fencing concern without changing the PR branch, merging it, or applying its migration.

## Finding

The draft migration `20261129100000_dang_operation_ledger_transactional_outbox.sql` uses PostgreSQL `now()` (transaction-start timestamp) in time-sensitive outbox and operation lease functions.

Affected functions include:

- `claim_agent_outbox`
- `complete_agent_outbox`
- `fail_agent_outbox`
- `claim_agent_operation`
- `renew_agent_operation_lease`
- `reconcile_expired_agent_operations`
- `complete_agent_operation`

The most important risk is in lease renewal and completion predicates such as `lease_expires_at > now()`. If a transaction begins before lease expiry and then waits on a row lock until after expiry, `now()` remains the earlier transaction-start time. A stale worker may therefore pass a lease-expiry check using a timestamp that no longer represents wall-clock time.

This is inconsistent with the wall-clock fencing correction already used in the existing run-lease migration line.

## Recommended correction before PR approval

Use `clock_timestamp()` for all lease acquisition, expiry comparisons, renewal, completion, and outbox acknowledgement/failure fencing in the operation-ledger migration. Keep the token and generation predicates unchanged. Add a migration-contract test that asserts each lease-sensitive function uses wall-clock time and does not use transaction-start `now()` for lease boundaries.

The correction must be validated by:
1. Disposable PostgreSQL migration replay.
2. SQL tests for lease expiry while waiting on row locks.
3. Stale-token and stale-generation completion/renewal rejection tests.
4. Python adapter/worker tests.

## PR and environment safety

- PR #4 remains open and draft; it was not merged.
- No changes were retained on the PR feature branch during this review.
- No canonical Supabase/Neon database, Storage, n8n workflow, Cloudflare configuration, billing setting, secret, or production deployment was changed.
- No claim is made that the draft migration or its tests have passed.

## Gate

Do not approve or apply the operation-ledger migration until the wall-clock lease correction and disposable PostgreSQL validation are complete. This is independent of the unresolved seven-file canonical migration-source recovery blocker.
