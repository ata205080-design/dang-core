# Phase 175 — Outbox recovery and concurrency contract audit

## Scope

Source-level review only. This phase inspects the transactional outbox SQL contract, operation lease fencing, worker completion ordering, retry behavior, and recovery semantics. It does not change the production database, deploy services, or activate integrations.

## Verified source invariants

- `claim_agent_outbox` claims rows under `FOR UPDATE SKIP LOCKED`, assigns a fresh UUID lease token, binds the worker identity, and establishes an expiry.
- The worker claims one outbox event immediately before processing it; it does not hold a serial batch of expiring deliveries.
- `renew_agent_outbox_lease` renews only a currently processing row with the exact lease token and a lease that has not expired. The function rejects durations outside 15–300 seconds and is executable only by `service_role`.
- `complete_agent_outbox` and `fail_agent_outbox` both require processing state, the current lease token, and a non-expired lease. A stale worker cannot acknowledge or reschedule a reclaimed delivery.
- `claim_agent_operation` scopes the operation by organization and operation ID, and an expired running operation is moved to `unknown_outcome` rather than blindly executed again.
- Operation lease renewal is fenced by organization, operation ID, worker ID, lease token, and monotonically increasing lease generation.
- The worker persists operation completion before acknowledging the outbox event. If completion persistence fails, it does not acknowledge or retry the event in that same path. If the operation is already terminal on a later delivery, the worker can acknowledge without repeating the side effect.
- A handler exception, lost operation/outbox lease, cancellation, or secret-bearing result is treated as an ambiguous outcome and quarantined rather than blindly redelivered.
- Worker cancellation explicitly cancels and awaits the handler task, attempts to persist `unknown_outcome`, and acknowledges only when that persistence succeeds.

## Audit result

No additional deterministic defect was established in the reviewed source paths during this phase. The existing SQL contract includes current-token renewal, expiry non-resurrection, fresh-token reclaim, stale-token rejection, and completion with the fresh token. Python regression coverage includes just-in-time claiming, paired lease renewal, lease-loss quarantine, completion-persistence failure, and worker cancellation.

This is a source review result, not a test pass. No Python, Ruff, PostgreSQL, or runtime test was executed as part of this phase.

## Outstanding release blockers

1. Recover the seven authoritative historical baseline SQL files from the original workspace or a verified backup. Do not reconstruct them from schema snapshots.
2. Run the complete ordered migration chain and SQL contract suite against disposable PostgreSQL 17.
3. Obtain successful Python/Ruff and Squid runtime validation.
4. Close the documented approval-specific Durable Resume gap before connecting AgentCore to Durable Run.
5. Keep PR #7 Draft and unmerged until validation is green and release approval is explicit.

## Safety boundary

No production migration, schema change, data write, deploy, live provider activation, AgentCore wiring, merge, or change to PR #4 / PR #6 was performed.
