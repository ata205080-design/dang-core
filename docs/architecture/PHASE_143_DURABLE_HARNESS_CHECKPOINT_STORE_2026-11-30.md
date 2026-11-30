# Phase 143 — Durable Harness Checkpoint Store

Date: 2026-11-30
Branch: `feature/operation-ledger-outbox`

## Implemented

- Added `SupabaseHarnessCheckpointStore` over the existing `get_agent_run_resume_state` and `record_agent_run_step` RPC contracts.
- Checkpoints are appended as `harness.checkpoint.v1` run-step records; existing tool-step rows are not overwritten.
- Each write requires a caller-supplied UUID lease token. The existing database trigger and RPC contract enforce active run-lease fencing at the write boundary.
- The next append index is derived from the tenant-scoped, contiguous run-step state. A single active lease owner is required to avoid concurrent index allocation.
- Snapshots are JSON encoded, schema-versioned, capped at 60 KiB (below the database 64 KiB row-payload guard), and restored through Pydantic validation.
- Restore validates the requested run ID and organization against the snapshot, and fails closed if the latest checkpoint is corrupt, unsupported, or not committed. It never silently falls back to an older checkpoint.
- Checkpoint dictionaries reject common credential-bearing key names (password, secret, token, authorization, cookie, credential, API key).
- Added tests for round-trip restore, append index allocation, missing run/lease, rejected writes, oversized/secret payloads, corrupt latest checkpoint, and tenant mismatch.

## Existing database contract reused

The adapter only calls existing RPCs defined in tracked feature migrations:
- `get_agent_run_resume_state`
- `record_agent_run_step`

The run-step RPC requires an existing `agent_runs` row, and writes of succeeded/running/approval states require an active `agent_run_leases` row and matching fencing token. This adapter does not create runs or leases.

## Explicit limitations

- The adapter is not yet wired into AgentCore or the RecoveryWorker. It is a tested persistence boundary, not a claim that requests now resume after a server restart.
- The current application request path still lacks a verified, wired run-creation call that creates the `agent_runs` row before the API run. The seven canonical baseline migration SQL bodies are missing, so the exact run table creation/status contract cannot be reconstructed safely.
- A run's plan, current execution cursor, prior tool outputs, and pending approvals still need a canonical, bounded resume envelope and orchestrator integration. Do not serialize credentials, raw authorization data, or unrestricted tool payloads into a checkpoint.
- Existing feature migrations are source-only. The canonical database migration gate remains blocked until all seven exact baseline SQL files are recovered and the complete chain is replayed and reviewed.
- No migration, database mutation, worker activation, merge, or deployment was performed.

## Next integration steps

1. Recover and verify the seven original baseline SQL sources.
2. Confirm the canonical `agent_runs` create/status/request-id contract and wire run creation before AgentCore dispatch.
3. Claim/heartbeat/release the existing run lease around the entire run lifecycle.
4. Save sanitized Harness snapshots after each durable boundary, using the active lease token.
5. Restore the latest snapshot and reconstruct the exact pending plan step without redispatching completed or ambiguous side effects.
6. Add API-level authenticated resume and worker integration tests against disposable PostgreSQL, then staging.
