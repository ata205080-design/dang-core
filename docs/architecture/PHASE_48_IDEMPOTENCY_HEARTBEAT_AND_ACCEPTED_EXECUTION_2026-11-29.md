# Phase 48 — Idempotency Heartbeat and Accepted Execution Safety

## Finding

The dispatcher reserved a two-minute idempotency lease but did not renew it while an executor was running. In addition, an n8n `accepted` response was returned without being persisted. Once the reservation expired, a later identical request could reclaim it and dispatch the same external side effect again.

## Change

- Dispatcher renews the idempotency lease every 30 seconds while the executor is active, extending it by 120 seconds.
- If renewal is rejected or cannot be confirmed, the in-flight task is cancelled locally and the dispatcher returns an accepted/uncertain result. It does not publish a terminal result.
- Added a durable `accepted` idempotency state containing the executor response.
- The reservation RPC now returns `in_progress` for accepted records even after the lease timestamp expires. It never silently reclaims an accepted external execution for a second dispatch.
- The accepted-state write is fenced by organization, key, fingerprint, lease token, reserved status, and an unexpired lease.

## Recovery boundary

Accepted executions are now protected from blind replay, but this phase does not yet reconcile their external execution IDs to terminal outcomes. They remain visible as non-terminal records for a later observer/recovery integration. Missing execution evidence must lead to manual review, not automatic retry.

## Safety and verification

- Source changes only on the integration branch.
- No Supabase migration was applied; no live schema/data/RLS changed.
- No n8n workflow, Cloudflare Worker, secret, deployment, or PR merge changed.
- Tests added but not executed here; PostgreSQL migration and concurrency behavior remain unverified.
- Durable Agent Run route integration remains gated on recovery of the seven exact canonical baseline migration sources.
