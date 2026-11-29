# Phase 68 — Agent Run Continuation Gap Audit

Date: 2026-11-29
Branch: `integration/dang-backend-safe-consolidation-2026-11-29`
Scope: read-only audit of the live Agent Core request path and the existing run-recovery subsystem.

## Result

The execution persistence and recovery modules are present, but the normal `POST /v1/agent/run` path is not yet connected to them. This is an integration gap, not a reason to replace the existing idempotency, recovery, RAG, n8n, or security modules.

## Evidence

1. `AgentCore.handle()` obtains the current tool list, performs RAG/planning/guardrail evaluation, and dispatches each planned tool step in memory. It does not create or claim a durable agent run, persist a pending/running/succeeded step, load a saved plan, or resume from `get_run_resume_state()`.
2. `AgentCore.__init__()` has no run-persistence or run-lease dependency. The only resume method on AgentCore is the separate approved-tool continuation method.
3. `POST /v1/agent/run` accepts an optional `request_id`; if absent, the API generates a new UUID. Tool idempotency keys are derived from that request ID plus step/tool/arguments. Therefore a client retry that omits or changes request_id is not guaranteed to reuse the original per-step idempotency key.
4. `SupabaseExecutionPersistence` exposes run lease, step recording, and resume-state methods, but the audited normal request path does not call them.
5. The recovery worker is an explicitly invoked batch component; it does not create normal Agent Core runs or run a scheduler itself.
6. `SupabaseRecoveryActionHandler` currently handles only `VERIFY_EXTERNAL_RESULT`. `START_PENDING_STEP` and `CONTINUE_AFTER_COMPLETED` are deliberately deferred because a separately authorized continuation executor is not implemented. This is fail-closed and must not be bypassed by dispatching from the recovery worker.
7. The canonical baseline schema and required run tables/RPCs were previously found missing from the inspected Supabase project and their seven original migration sources are not present in the checked repository history. The candidate generated SQL is not an authoritative substitute.

## Risk

- A run initiated through the normal API is not yet guaranteed to be recoverable from durable run-step state after process loss.
- A retried request without a stable client-supplied request_id can derive a different step idempotency key.
- Recovery currently verifies an already-running external execution and records its success, but intentionally does not launch a pending step or advance the planner.

These findings do not prove that an external action has been duplicated; they identify the missing guarantees in the current request-to-recovery integration.

## Safe next sequence

1. Recover and verify the exact seven canonical baseline migrations from the original trusted source or backup. Do not synthesize them from catalog snapshots or generated candidates.
2. Reconcile the exact live schema/RPC signatures and run the existing migration gates in a disposable/test database.
3. Define the durable AgentRun contract: stable request identity, immutable plan/step snapshots, tenant/requester scope, step dependency results, approval state, and terminal response state.
4. Wire AgentCore to persist before dispatch, persist the exact external execution reference after acceptance, and resume only from the saved plan and successful persisted step outputs.
5. Implement a separately authorized continuation executor for pending steps and post-completion continuation. Keep ambiguous external outcomes quarantined; never re-plan or replay an external side effect from the original user message.
6. Add crash-boundary tests for every persistence/dispatch boundary and run Python/Ruff/SQL tests in CI with actual runner execution before verification/freeze.

## Phase 63 SQL source correction

A post-implementation audit found an incomplete dollar-quote delimiter around `public.list_recoverable_agent_runs` in the Phase 63 source migration. It has been corrected from `as $` / `$;` to the matching `as $$` / `$$;`. A static contract test now guards the complete function body. The migration remains source-only and has not been applied.

## Change and safety boundary

- This phase adds this audit record only; it does not introduce a second orchestration engine.
- No Supabase migration was executed and no database was modified.
- No n8n workflow, credential, schedule, Cloudflare, Neon, payment, secret, production deployment, merge, or PR was changed.
- No pytest, Ruff, or SQL execution is claimed. GitHub Actions previously returned jobs with `runner_id=0` and no steps, so those runs are not evidence of code execution.
- Phase 68 is an audit result, not a verified/frozen release.
