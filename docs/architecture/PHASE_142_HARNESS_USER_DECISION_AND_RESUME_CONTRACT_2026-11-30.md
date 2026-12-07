# Phase 142 — Harness Human Decision and Resume Contract

Date: 2026-11-30
Branch: `feature/operation-ledger-outbox`

## Implemented

- Added explicit user decisions: `continue`, `stop`, and `replan`.
- Continue moves PAUSED or WAITING_FOR_USER runs back to RUNNING.
- Replan moves those states to PLANNING and permits the planner to produce a revised plan.
- Stop moves the run to terminal CANCELLED.
- Every decision requires the expected current Harness version.
- Tenant ID must match the run's organization.
- The initiating actor may decide on their own run; owner/admin/manager may decide for another actor within the same tenant.
- WAITING_FOR_APPROVAL cannot be bypassed through Harness resume; it must use the existing approval gate and its persisted approval decision.
- Added tests for continue, replan, stop, cross-tenant denial, unauthorized actor denial, stale version, and approval-gate separation.

## Security contract

The function accepts organization, actor, and role as parameters, but its caller MUST derive them from verified server-side Supabase identity and active organization membership. Never accept these authorization fields from the user request body. This pure contract does not itself authenticate a user or prove active membership.

## Limitations

- Resume currently updates an immutable in-memory HarnessSnapshot only.
- No public API endpoint, persistent run repository, database RPC, or restart-safe worker resume was added.
- The next durable phase requires a verified run-creation contract and the canonical `agent_runs` schema. The repository's historical base migrations are incomplete; no replacement schema or migration is being invented.
- A replan decision changes the lifecycle to PLANNING but does not itself call Planner or execute the revised plan. The durable orchestrator must do that after persistence and authorization are wired.

## Non-actions

No Supabase migration or database mutation, external integration provider change, worker activation, merge, deployment, or release was performed.
