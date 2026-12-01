# Phase 181 — Approval-aware Durable Resume source audit

Date: 2026-12-01
Branch: `feature/backend-architecture-alignment`
PR: #7 (Draft; base branch unchanged)

## Scope and evidence

This phase re-read the current branch versions of:

- `apps/api/src/dang/core/agent.py`
- `apps/api/src/dang/core/harness.py`
- `apps/api/src/dang/core/durable_run.py`
- `apps/api/src/dang/tools/dispatcher.py`
- `apps/api/src/dang/tools/supabase_execution_persistence.py`
- `apps/api/src/dang/tools/operation_worker.py`
- `docs/architecture/PHASE_165_APPROVAL_DURABLE_RESUME_GATE_2026-11-30.md`
- `docs/architecture/PHASE_142_HARNESS_USER_DECISION_AND_RESUME_CONTRACT_2026-11-30.md`
- existing Durable Run and durable dispatcher tests.

This is a source-level contract audit only. No tests were run, no SQL was executed, and no database, deployment, provider, worker, or external integration was changed.

## Verified current behavior

1. `AgentCore.handle` creates a new in-memory `HarnessSnapshot` with `run_id=uuid4()`. Its comment explicitly says a durable run ID must come from the database create-or-replay RPC.
2. The approval return path transitions that in-memory snapshot to `WAITING_FOR_APPROVAL` and returns the plan, step results, and snapshot. It does not call `save_checkpoint`, `DurableRunCoordinator.suspend`, or persist an approval-aware plan envelope.
3. The approval ID is returned by the dispatcher in the `ToolExecutionResult`; the AgentCore return path does not embed that ID, the exact pending step, or its execution snapshot in a durable checkpoint.
4. `HarnessSnapshot` supports a versioned JSON checkpoint, plan ID, current step ID, and checkpoint version. These fields are not populated with the approval-resume execution contract by the current AgentCore path.
5. `DurableRunCoordinator.suspend` and the persistence adapter can persist a suspended snapshot and release a current run lease atomically through the existing suspension RPC contract. The suspension API accepts `waiting_for_approval`, but this alone does not create an approval-specific resume protocol.
6. Generic `DurableRunCoordinator.resume` explicitly excludes `waiting_for_approval`; existing tests assert that it does not call the generic resume RPC for approval waits.
7. The dispatcher has a separate approval boundary: it validates the approval against tenant/requester/request/tool/version/fingerprint/expiry and retrieves the service-only approved execution snapshot. The snapshot contains the exact tool arguments and original idempotency key.
8. The Phase 165 gate already records that the exact plan envelope, pending step, approval ID, durable checkpoint linkage, atomic approved resume, and audit linkage are not yet integrated.

## Phase 181 findings

### Confirmed integration gap

The approval decision and tool execution snapshot are durable, and generic run suspension/resumption primitives exist, but there is no end-to-end binding between them and the exact suspended AgentCore plan. A durable run can therefore not safely reconstruct which step is waiting, which approval authorizes it, and which immutable approved tool payload must be executed next.

### Required invariants for a future approval-resume implementation

The approval-specific operation must be a distinct server-side contract. It must not reuse or weaken generic resume.

- **Identity:** bind run ID, organization ID, original actor ID, original request ID, plan ID, pending step ID, tool ID/version, approval ID, and the approval payload fingerprint.
- **Immutable execution envelope:** persist the exact plan representation needed to resume, ordered step identities/dependencies, exact pending step, resolved arguments, original tool idempotency key, and the approved execution snapshot hash. Do not regenerate arguments or re-plan during approval resume.
- **Approval revalidation:** at resume time, re-check approved state, expiry, distinct approver, active approver authorization, tenant/requester/tool/version/fingerprint binding, and retrieve the authoritative service-only execution snapshot. Compare the full canonical payload, not only a client-supplied hash.
- **Checkpoint integrity:** bind the envelope to the durable run and checkpoint version; reject missing, malformed, oversized, mismatched, or stale envelopes. Never accept envelope fields from the caller as authoritative.
- **Fresh fencing:** acquire a new run lease/fencing token and atomically validate approval + checkpoint + run status/version + resume idempotency key before changing the run to executable state.
- **Exactly-once safety boundary:** execute only the one approved pending step with its original idempotency key; never replay completed steps. A lost/ambiguous external outcome must become `unknown_outcome`, not an automatic fresh execution.
- **Audit:** atomically or transactionally link the approval decision, approval ID, approver, run, pending step, checkpoint revision, resume idempotency key, and worker fence in append-only audit evidence.
- **Fail closed:** approval rejection, expiry, revocation/ineligible approver, payload drift, stale checkpoint, stale fence, missing audit linkage, or any contract mismatch must not invoke the tool executor.

## Database and migration gate

The seven historical baseline SQL sources are still missing from the repository. The existing Durable Run feature migrations depend on the canonical baseline and cannot be treated as a complete replayable database history. Do not invent or reconstruct those sources from the live schema.

Consequently, Phase 181 does not add an approval-resume RPC or migration. Doing so before the authoritative schema and migration chain are recovered and replayed on disposable PostgreSQL 17 would create an unverifiable database contract.

## Verification status

- Source files and existing contracts: inspected.
- New code or SQL: none.
- Python, Ruff, SQL, PostgreSQL 17, concurrency, crash-injection, and end-to-end tests: not run.
- Production DB, deployment, provider activation, AgentCore/Durable Run wiring, and merge: not performed.
- GitHub Actions: no manual rerun initiated; prior runner failures with `steps: null` do not establish a test result.

## Exit decision

**Phase 181 is a completed source-level audit, not an implementation or test pass.** The approval-aware Durable Resume feature remains blocked. The next safe action is recovery and verification of the seven original baseline migration sources, followed by disposable PostgreSQL 17 replay and only then a separately reviewed approval-specific schema/RPC design. AgentCore must remain disconnected from Durable Run for approval waits until the full contract and tests pass.
