# Phase 50 — Expired Lease No-Replay Guard

## Status: Source-only hardening; not tested or deployed

### Finding

The Phase48 dispatcher heartbeat attempts to renew a two-minute idempotency lease every 30 seconds. If renewal fails, cancelling the local coroutine does not prove that the external n8n execution stopped. HTTP cancellation may not terminate a remote workflow or undo a side effect.

The previous Phase48 reservation function reclaimed an expired `reserved` record by rotating its lease token and returning `acquired`. That could permit a second worker to repeat an external side effect while the first n8n execution was still running.

### Change

The Phase48 migration now changes the expired-reservation branch:

- An expired `reserved` row is atomically changed to `accepted`.
- Its response records `IDEMPOTENCY_LEASE_EXPIRED_UNCERTAIN`.
- The reservation RPC returns `in_progress` with that response.
- It does not rotate the lease token and does not return `acquired`.
- The dispatcher now catches an exception while persisting a normal `accepted` response and returns an explicit uncertain `accepted` result instead of leaking an unhandled persistence exception.

The Phase48 migration now updates both existing PostgreSQL constraints: the response-consistency constraint and the separate status allowlist constraint. Without updating the status allowlist, PostgreSQL would reject `accepted` even though the response constraint permits it. The migration preflight now fails closed if either expected constraint is absent. No new status or table is introduced.

### Trade-off

This is deliberately fail-closed. A worker crash before the external side effect starts can leave a key quarantined just like a worker crash during an external side effect. Automatic recovery is intentionally sacrificed until a trusted external execution observer can prove the outcome. A human or trusted reconciler must not mark the execution terminal based only on local timeout/cancellation.

### Scope

- Updated `supabase/migrations/20261129130000_dang_accepted_execution_idempotency.sql`.
- Updated `apps/api/src/dang/tools/dispatcher.py`.
- Added a source-contract test for the no-reclaim branch.
- No new migration file; the existing source-only Phase48 migration was hardened before application.

### Verification limits

Files were written to and fetched back from the integration branch. Tests were not executed and CI status has not been established. The migration remains unapplied. No Supabase, n8n, Cloudflare, secret, deployment, or production state was changed.
