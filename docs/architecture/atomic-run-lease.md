# Atomic Run Lease

## Purpose

A run lease prevents two workers from processing the same organization-scoped agent run at the same time. Each successful claim receives a new random fencing token.

## Database invariants

- One lease row per organization and run.
- A lease can be acquired only for an existing run in queued or running state.
- A live lease cannot be stolen; a new claim succeeds only after expiry.
- Claiming a run locks the matching agent_runs row before attempting the lease upsert.
- Renewal and release require the exact worker ID and current fencing token.
- A database trigger validates the active lease token on every transition to running, awaiting_approval, succeeded, failed, or skipped. A service credential alone cannot bypass stale-worker fencing.
- All lease RPCs are executable only by service_role; no browser role can claim or renew leases.
- Lease duration is bounded to 15–300 seconds.
- Expired leases can be reclaimed, but the new token fences out stale workers.

## Operational contract

A worker must:
1. Claim the run before reading or modifying its execution state.
2. Pass the fencing token to every non-pending run-step write.
3. Renew before expiry while actively processing.
4. Stop immediately when renewal reports lost.
5. Release only after reaching a durable terminal or waiting state.

This migration is source-only. It has not been applied to the canonical Supabase project. The worker scheduler, external integration provider observer, and business-effect verifier remain separate implementation steps.
