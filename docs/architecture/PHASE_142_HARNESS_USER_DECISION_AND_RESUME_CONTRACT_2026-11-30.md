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
- The initiating actor may continue, replan, or stop their own run. An owner/admin/manager may stop another member's run within the same tenant. A different actor may not continue or replan the original actor's run; delegated execution requires a separate explicit, audited authorization contract.
- WAITING_FOR_APPROVAL cannot be bypassed through Harness resume; it must use the existing approval gate and its persisted approval decision.
- Added tests for continue, same-actor replan, stop, manager cancellation of another actor's run, denial of manager-driven cross-actor continue/replan, cross-tenant denial, stale version, and approval-gate separation.

## Security contract

The function accepts organization, actor, and role as parameters, but its caller MUST derive them from verified server-side Supabase identity and active organization membership. Never accept these authorization fields from the user request body. This pure contract does not itself authenticate a user or prove active membership.

## Limitations

- Resume currently updates an immutable in-memory HarnessSnapshot only.
- No public API endpoint, persistent run repository, database RPC, or restart-safe worker resume was added.
- The next durable phase requires a verified run-creation contract and the canonical `agent_runs` schema. The repository's historical base migrations are incomplete; no replacement schema or migration is being invented.
- A replan decision changes the lifecycle to PLANNING but does not itself call Planner or execute the revised plan. The durable orchestrator must do that after persistence and authorization are wired.

## Non-actions

No Supabase migration or database mutation, external integration change, worker activation, merge, deployment, or release was performed.


## Security follow-up — delegated resume boundary (2026-11-30)

A source audit compared the pure Harness decision helper with the AgentResumeEnvelope restore contract. The latter binds a restored execution plan to its original actor, while the former previously allowed an owner/admin/manager to continue or replan another member's run. That mismatch could authorize a lifecycle transition that the execution restore layer cannot safely honor.

The contract is now tightened:
- Only the original actor may continue or replan a paused/waiting-for-user run.
- An owner/admin/manager may stop another member's run within the same tenant.
- Approval waits remain exclusively governed by the persisted approval gate.
- Delegated continuation is explicitly deferred until a separately audited delegated-actor model exists.

Regression tests were added for manager cross-actor continue/replan denial and authorized manager cancellation. Tests are authored but not verified as passing because the current GitHub Actions jobs fail before steps start.
