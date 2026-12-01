# Phase 183 — AgentCore approval checkpoint integration gap

Date: 2026-12-01
Branch: `feature/backend-architecture-alignment`
PR: #7 (Draft; base unchanged)

## Scope and evidence

This is a source-level audit of the current branch. It does not claim runtime validation.

Reviewed:
- `apps/api/src/dang/core/agent.py`
- `apps/api/src/dang/core/harness.py`
- `apps/api/src/dang/core/harness_persistence.py`
- `apps/api/src/dang/core/resume_contract.py`
- `apps/api/src/dang/tools/contracts.py`
- `apps/api/src/dang/tools/dispatcher.py`

## Confirmed gap

1. `ToolExecutionResult` contains an optional `approval_id`.
2. `ToolDispatcher.dispatch` creates an approval request and returns `AWAITING_APPROVAL` with that ID.
3. `AgentCore.handle` sees `AWAITING_APPROVAL` and transitions its in-memory Harness snapshot to `WAITING_FOR_APPROVAL`.
4. The branch does not save the plan envelope, exact pending step, approval ID, approved execution snapshot reference/hash, or original tool idempotency key into that Harness checkpoint at this transition.
5. The returned `AgentRunResult` includes the result tuple, so the approval ID is observable in the immediate response object, but that is not equivalent to a durable, fenced checkpoint.
6. `SupabaseHarnessCheckpointStore` can append fenced snapshots, but `AgentCore` does not receive or invoke that store in the reviewed constructor/approval path. The current run ID in `AgentCore.handle` is generated in memory, and the comment explicitly says a durable run ID must come from database create-or-replay RPC, never request_id.

This confirms the Phase 180/182 blocker at the integration boundary. It would be unsafe to claim durable approval resume is implemented.

## Existing safety that must be preserved

- `resume_run` explicitly rejects `WAITING_FOR_APPROVAL` with `HARNESS_APPROVAL_MUST_USE_APPROVAL_GATE`.
- `restore_resume_envelope` rejects a plan step that still requires approval with `RESUME_APPROVAL_GATE_REQUIRED`.
- Dispatcher validates the approved execution snapshot against tool, version, arguments, and original idempotency key before proceeding.
- Generic user resume must remain unavailable for approval waits.

## Required implementation sequence

1. Introduce a server-owned durable-run context supplied only after the canonical create-or-replay RPC returns a real run ID and active lease/fencing token.
2. On approval creation, construct a versioned approval-pending checkpoint from the exact immutable plan, completed successful steps, pending step, approval ID, original request/actor/tenant, tool ID/version, original idempotency key, and a server-only execution snapshot reference plus canonical digest.
3. Persist that checkpoint through the existing fenced checkpoint adapter before returning `awaiting_approval`. If persistence fails, fail closed; do not report a resumable approval wait.
4. Ensure the approval persistence record and checkpoint are linked consistently. Because they are currently separate persistence boundaries, do not claim atomicity until a database transaction/RPC can commit approval, checkpoint, audit, and continuation intent together.
5. Implement a dedicated approval-resume service/RPC after baseline recovery and PostgreSQL 17 migration replay. It must re-read and validate the authoritative approval snapshot, use a fresh run fence, enforce one continuation, and append audit/outbox state atomically.
6. Have the worker resume only the exact pending step with the original idempotency key; do not re-plan and do not replay completed steps.
7. Add crash/concurrency/tenant/approval-drift tests and execute them against disposable PostgreSQL 17 and the Python suite.

## Blocking prerequisites

- Recover the seven original baseline migration source files from the original workspace or a verified backup. Do not reconstruct them from schema snapshots.
- Replay the full ordered migration chain on disposable PostgreSQL 17.
- Confirm the existing run creation/lease and run-step RPC contracts from original SQL sources.
- Obtain real execution evidence for Python, SQL, RLS/grants, and fault-injection tests.

## Exit status

**Phase 183 audit is complete as a source-level finding. The approval checkpoint integration remains unimplemented.** No production schema, deployment, provider, AgentCore durable wiring, or PR merge was changed. No tests were run in this phase.
