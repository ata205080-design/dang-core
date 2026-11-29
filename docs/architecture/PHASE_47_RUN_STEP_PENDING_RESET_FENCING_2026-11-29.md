# Phase 47 — Run-Step Pending Reset Fencing

## Finding

The existing `agent_run_steps_require_active_lease` trigger required a live run lease for transitions whose NEW status was running, awaiting approval, or terminal. It did not require a lease when NEW status was pending. Because `record_agent_run_step` permits updates to any non-succeeded step, a stale service worker could reset an already-running/failed/awaiting-approval step to pending without presenting a current lease token. That could erase progress metadata and make recovery select the wrong next action.

## Change

The existing trigger function is replaced in place. A live matching lease is now required when:
- the new status is anything other than pending; or
- this is an UPDATE and the old status was already beyond pending, even if the new status is pending.

This preserves pre-claim insertion/staging of pending plan steps and pending-to-pending staging updates, while fencing state resets after execution has started. The existing trigger identity and table are unchanged.

## Safety

- Additive forward migration only on the integration branch.
- No Supabase migration applied; no live schema/data/RLS changed.
- No n8n, Cloudflare, credentials, deployment, or workflow activation changed.
- Source-contract test added; not executed here. PostgreSQL trigger behavior still requires disposable-database validation.
- Full Agent Run route remains gated on recovery of the seven exact canonical baseline SQL sources and end-to-end lifecycle validation.
