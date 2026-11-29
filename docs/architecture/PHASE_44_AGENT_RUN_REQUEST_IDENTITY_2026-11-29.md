# Phase 44 — Agent Run Request Identity

## Scope delivered

- Added a deterministic SHA-256 fingerprint for an Agent Run request envelope.
- The fingerprint binds organization, authenticated user, request ID, optional conversation ID, exact message content, language, and a version marker.
- Canonical JSON serialization is deterministic, Unicode-safe, and rejects non-finite JSON values.
- Added focused tests for stability, tenant/actor/request separation, input changes, Unicode, and invalid empty inputs.

## Safety boundary

This phase is source-only. It does not change the active `/v1/agent/run` route, Supabase schema, SQL functions, RLS policies, n8n workflows, Cloudflare, credentials, or deployment.

The helper is not a durable idempotency implementation by itself. It must be supplied to the existing Supabase idempotency reservation before any side effect, and the route must handle acquired/in-progress/replayed/conflict outcomes before conversation writes or Agent Core execution.

## Remaining lifecycle integration blockers

1. The current route still calls `AgentCore.handle` directly and does not create/load a durable Agent Run before planning.
2. Existing persistence exposes reservation, lease, step, approval-snapshot, and resume-state RPC adapters, but the exact canonical SQL source for the historical migration chain has not been recovered and reconciled.
3. The active route does not persist an immutable plan envelope, nor does it claim a run lease and fence each state transition.
4. Approval decisions persist, but the route does not resume the same stored run snapshot after approval.
5. A terminal response and trusted usage record are not yet committed as one verified lifecycle.

## Gate

No production database operation or migration is authorized by this phase. Do not wire the helper into the live route until the request reservation contract, replay response shape, and canonical RPC/migration definitions are verified together.
