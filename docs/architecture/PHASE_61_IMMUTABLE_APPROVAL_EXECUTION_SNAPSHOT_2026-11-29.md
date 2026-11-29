# Phase 61 — Immutable Approved Execution Snapshot

Date: 2026-11-29  
Branch: `integration/dang-backend-safe-consolidation-2026-11-29`  
Status: forward migration and source-contract tests added; neither SQL nor tests have been executed.

## Finding

The original approval-creation RPC upserted `approval_execution_payloads.execution_snapshot` when a duplicate pending approval was encountered. The approval fingerprint covers tool, version, tenant, actor, and arguments, but not the idempotency key. A repeated request with the same business arguments and a different idempotency key could therefore replace the key associated with the pending approval before a decision was made.

This is not an acceptable immutable approval boundary: an approval must bind to the exact execution snapshot, including its idempotency key.

## Change

Added forward-only migration:

`supabase/migrations/20261129150000_dang_immutable_approval_execution_snapshot.sql`

The replacement RPC:

1. Preserves the existing eight-argument function signature and service-role-only execute grant.
2. Validates the exact runtime idempotency-key grammar and 16–128 character bounds.
3. Inserts a snapshot only once with `ON CONFLICT (approval_id) DO NOTHING`.
4. Locks and reads the stored snapshot.
5. Rejects a repeated pending request if its supplied snapshot differs from the original stored snapshot.
6. Leaves the original snapshot unchanged when a duplicate request has an identical snapshot.

Added source-contract tests in `tests/test_immutable_approval_execution_snapshot_migration.py` and included that test file in the CI lint list.

## Safety

- This is a new forward migration; no historical migration was rewritten.
- No migration was applied to Supabase.
- No live data, approval, n8n workflow, Cloudflare, Neon, secret, scheduler, or deployment was changed.
- The migration depends on the existing approval tables and RPC chain. The seven missing canonical baseline source migrations remain an independent blocker to reproducible database rollout.

## Verification required

- Execute the source-contract tests and complete Python suite.
- Replay the migration chain in a disposable PostgreSQL database after the canonical baseline source is recovered.
- Add a database-level test: same pending request + identical snapshot returns the existing approval; same pending request + different idempotency key fails and leaves the original snapshot untouched.
- Do not apply to the canonical Supabase project until baseline recovery, disposable replay, and explicit production approval.

## CI execution note

The integration-branch push trigger was exercised. GitHub created the workflow runs, but all jobs terminated immediately with `runner_id = 0` and no execution steps. This indicates no hosted runner was allocated; it is not evidence that pytest or Ruff passed or failed. The repository's previously observed Actions-minute exhaustion may explain the runner unavailability, but the run metadata alone does not prove the billing cause. Static contract checks against the fetched migration, adapter, test, and workflow sources were completed; the actual Python and PostgreSQL tests remain unexecuted.
