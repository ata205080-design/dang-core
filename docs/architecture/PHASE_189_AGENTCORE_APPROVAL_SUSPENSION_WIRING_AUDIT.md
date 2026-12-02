# Phase 189 — AgentCore approval suspension and durable checkpoint wiring audit

Date: 2026-12-01
Repository: `ata205080-design/dang-core`
Branch: `feature/backend-architecture-alignment`
Audited head: `11618d112944b8b18d7ff31eae4554b2fbe3e360`

## Scope

Read-only source audit of the actual AgentCore `handle()` path, Harness snapshot lifecycle, checkpoint adapter, durable-run coordinator, and dispatcher approval contract. No runtime, SQL, migration, production, or deployment changes were made.

## Confirmed positive controls

- `AgentCore.handle()` creates an in-memory `HarnessSnapshot` and explicitly documents that its generated run UUID is not a durable run identity.
- Dispatcher approval validation binds the approval to tenant, requester, tool/version, arguments, original request ID, and idempotency key.
- The generic Harness `resume_run()` rejects `WAITING_FOR_APPROVAL` with `HARNESS_APPROVAL_MUST_USE_APPROVAL_GATE`.
- The generic Durable Run coordinator documents and enforces that approval-waiting runs must not resume through its generic resume path.
- `SupabaseHarnessCheckpointStore` validates JSON size, rejects secret-like checkpoint keys, verifies tenant/run identity, and appends fenced run-step checkpoints. It requires the caller to have already created the durable run and hold its active lease.

## Confirmed integration gaps

1. **AgentCore does not own or receive the checkpoint store/coordinator.** The current constructor accepts operation ledger/worker and Harness policy, but no DurableRunCoordinator or SupabaseHarnessCheckpointStore. The `handle()` path creates an in-memory run snapshot itself.
2. **No checkpoint save occurs in the approval branch.** When dispatcher returns `AWAITING_APPROVAL`, AgentCore transitions the in-memory snapshot to `WAITING_FOR_APPROVAL` and returns. It does not serialize the plan, ordered steps, current step index, resolved arguments, prior step results, approval ID, original request identity, or approval snapshot binding into the checkpoint store.
3. **No atomic durable suspension is invoked from AgentCore.** The checkpoint adapter is not a substitute for the atomic `suspend_agent_run` RPC: the durable run status/checkpoint/lease release must be committed as one fenced transition.
4. **No approval-specific resume entrypoint is wired to AgentCore.** Generic resume intentionally rejects approval waits. There is no verified end-to-end route that reloads the exact suspended plan, authenticates the approver, revalidates the authoritative approval state and immutable execution snapshot, obtains a fresh fence, and resumes only the approved pending step.
5. **Current AgentCore execution can continue only in the live call.** The local `plan`, successful-step sets/results, and loop history are stack-local. A process crash after suspension cannot reconstruct them from the returned in-memory result.

## Required design before implementation

- Establish a database-created durable run identity and acquire a fresh worker lease before any durable AgentCore execution.
- Define a versioned, bounded, secret-free checkpoint schema that contains the complete plan envelope and ordered step progress, with explicit step state and the exact approval reference.
- Bind the pending approval to stable tenant, actor/requester, tool ID/version, canonical arguments, original operation/request identity, and original idempotency key. A transport retry ID must not replace the original operation identity.
- Model approval states distinctly (pending, approved, rejected, expired, missing) and fail closed on unknown or inconsistent states.
- Implement a dedicated approval-resume gate. It must authenticate the approver from server-side identity, enforce tenant and approver policy, reload the authoritative approval and immutable snapshot, compare all identity/fingerprint fields, and reject any mutation.
- In one fenced database transition, verify the expected run/checkpoint/snapshot versions, record the approval decision/audit event, move the run from waiting to claimable/running, and establish idempotent resume identity. A stale worker or duplicate approval must not acquire execution.
- After acquiring a fresh lease, restore and validate the checkpoint, revalidate the pending step and tool policy, execute only the approved operation with the original idempotency key, then checkpoint each subsequent transition.
- Preserve the generic resume rejection for `WAITING_FOR_APPROVAL`; do not weaken request-ID, tenant, actor, snapshot, or lease-fencing validation.

## Required regression tests

1. Crash immediately after atomic suspension; restore the same plan and pending step from PostgreSQL.
2. Crash after approval decision but before resume response; retry returns the same resume identity without duplicate execution.
3. Two concurrent resume attempts; exactly one obtains the lease and executes.
4. Stale lease token, stale checkpoint version, stale snapshot version, and mismatched tenant/actor all fail closed.
5. Altered tool ID/version, arguments, approval ID, original request ID, or idempotency key blocks execution.
6. Pending/rejected/expired/missing approval states remain distinguishable; only approved can pass the dedicated gate.
7. Approved step executes once; later plan steps resume in order without replaying completed external side effects.
8. Generic `resume_run()` continues rejecting `WAITING_FOR_APPROVAL`.

## Validation and release gates

- Current audited head had successful automatic CI runs: Python Quality `46627557241`, Durable Run PostgreSQL Contract `46627557280`, and Squid Egress Proxy Runtime `46627557340`. These validate the committed source and disposable CI fixtures; they do not prove AgentCore approval-resume end-to-end because that integration is not wired.
- The seven authoritative historical baseline migration SQL files remain absent from the repository. They must be recovered byte-for-byte from the original developer workspace or a verified backup. No schema-based reconstruction or placeholder migration is permitted.
- Until baseline recovery and the full approval lifecycle tests pass, do not wire AgentCore to Durable Run, apply migrations to the canonical Supabase project, deploy, or merge PR #7.

## Exit status

**Phase 189 source audit complete; approval-specific AgentCore durable suspension/resume remains incomplete and release-blocked.** This report does not claim implementation or test coverage that is not present.
