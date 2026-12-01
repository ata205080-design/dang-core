# Supabase Recovery Candidate Source

## RPC contract

The source uses `public.list_recoverable_agent_runs(p_limit)`, which returns only `organization_id` and `run_id` for runs in `queued` or `running` state whose lease row is absent or expired.

The SQL function:
- Requires a batch limit from 1 to 100.
- Joins by both organization ID and run ID.
- Uses the database clock for lease expiry.
- Orders older runs first with a stable UUID tie-breaker.
- Is executable only by `service_role`; browser roles are explicitly revoked.

## Safety boundary

Candidate discovery is not a claim. Multiple schedulers may discover the same run. The worker must still call `claim_agent_run`, which is the authoritative atomic lease operation. Only the winner proceeds.

This source must be constructed with a server-side Supabase service-role client. Never expose that client or its key to a browser, model input, or tenant-controlled workflow.

## Deployment gate

The migration is source-only. The canonical database currently has no `agent_run_leases` or `agent_run_steps` table because the execution migrations have not been applied. Do not deploy this RPC until the exact seven baseline migrations and the full execution migration chain have passed clean replay and staging tests.
