# Phase 57 — Run-Step Recovery Lease Handoff Audit

Date: 2026-11-29
Branch: `integration/dang-backend-safe-consolidation-2026-11-29`
Scope: read-only source audit. No SQL executed and no canonical database changed.

## Finding: a new run-lease owner cannot take over an already-fenced step

Severity: High — recovery liveness / operational correctness.

### Evidence

The migration `supabase/migrations/20261126233000_dang_run_step_workflow_reference.sql` replaces `public.record_agent_run_step`. Its upsert has this additional predicate:

```sql
where agent_run_steps.status <> 'succeeded'
  and (
      agent_run_steps.lease_token is null
      or agent_run_steps.lease_token = excluded.lease_token
  )
```

The same function writes the incoming lease token using:

```sql
lease_token = coalesce(excluded.lease_token, agent_run_steps.lease_token)
```

The later migration `20261129120000_dang_run_step_pending_reset_fencing.sql` changes the trigger so an UPDATE of a previously non-pending step must carry a token matching the currently active, unexpired row in `public.agent_run_leases`.

### Failure scenario

1. Worker A claims a run and records a step with lease token A.
2. Worker A's run lease expires.
3. Worker B claims the same run and receives a new lease token B.
4. Recovery attempts to update the existing step using token B.
5. The trigger would accept token B if it matches the current active run lease, but the upsert predicate rejects the update because the stored step token A is non-null and differs from B.

Consequently, a previously fenced step can be left unmodifiable by its legitimate new lease owner. This can prevent recovery from recording progress or resetting/restarting the step after a worker handoff.

### Recommended correction — not applied

The SQL write boundary should rely on the active-lease trigger to validate the *new* token, while permitting a legitimate new lease owner to replace the old step token. Preserve the `status <> 'succeeded'` terminal guard. Review the intended behavior for pending-to-pending staging and ensure the trigger continues to reject stale tokens.

Add regression coverage for:
- worker A writes a step with token A;
- A's lease expires and worker B obtains token B;
- B can update the step with token B;
- A cannot update it after B owns the lease;
- succeeded steps remain immutable;
- a pending-to-pending pre-claim staging update remains supported.

The correction should be delivered as a forward-only follow-up migration replacing the RPC body, not by editing an already-recorded migration. Validate in a disposable PostgreSQL/Supabase-compatible database before considering staging or production.

## Other checks in this pass

- The ordered execution migrations define the idempotency lease token in `20261126220000_dang_idempotency_lease_fencing.sql` before later fencing/renewal/accepted-state migrations consume it.
- The accepted-state migration explicitly checks for the expected table, columns, and named status/response constraints before altering them.
- Approval execution snapshots are stored in a service-role-only table and fetched only for an approved, unexpired request with matching tenant/requester/tool/fingerprint fields.
- The seven canonical baseline SQL sources remain absent; this prevents safe full-chain replay and integration validation.
- No live migration, n8n workflow, Cloudflare setting, secret, scheduler, or deployment was changed.

## Verification status

This is a static source finding, not a reproduced PostgreSQL runtime failure. No tests or database replay were executed in this phase. The proposed correction remains unapplied pending disposable-database validation.
