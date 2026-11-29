# Phase 46 — Bounded Idempotency Lease Renewal

## Finding

The idempotency reservation lease is initially two minutes, while the tool adapter and connector contract allow executions lasting longer (up to five minutes). The persistence adapter had no renewal RPC. A legitimate long-running worker could therefore finish after its reservation expired, be correctly rejected by expiry fencing, and lose the ability to store its terminal result.

## Change

- Added `renew_execution_idempotency_lease`, bounded to 15–300 seconds.
- Renewal requires the same organization, idempotency key, payload fingerprint, lease token, reserved status, and an unexpired lease.
- Expired or superseded workers cannot revive a lease.
- Added a Python adapter method with matching validation and boolean response checks.
- Added source-contract tests for fencing, expiry, bounds, and service-role-only execution.

## Important runtime boundary

This phase adds the safe primitive only. It does not automatically renew leases, alter dispatch timing, or change the active Agent Run route. A future worker integration must schedule renewal before expiry, stop/abort work when renewal returns false, and never retry an external side effect unless its idempotency guarantees are independently verified.

## Safety and verification

- Source changes only on the integration branch.
- No Supabase migration was applied; no live schema/data/RLS changed.
- No n8n workflow, Cloudflare Worker, secret, deployment, or PR merge changed.
- Source tests were added but not executed in this environment; PostgreSQL concurrency behavior remains unverified.
- Durable Agent Run route integration remains gated on recovery of the seven exact canonical baseline migration sources.
