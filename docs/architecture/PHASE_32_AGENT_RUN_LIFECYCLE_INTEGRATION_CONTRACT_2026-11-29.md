# Phase 32 — Agent Run Lifecycle Integration Contract and Safe Wiring Design
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope and safety
Read-only source and migration review of the active `/v1/agent/run` route, `AgentCore.handle`, planner contracts, tool dispatcher, run-step persistence RPCs, recovery candidate query, and lease fencing SQL. This phase records a concrete integration contract. Documentation only: no application code, migration, database, n8n, Cloudflare, CI, or production setting was changed. No tests were executed.

## 1. Confirmed current request lifecycle
The active API route:
1. Authenticates the Supabase access token and active organization membership.
2. Uses caller-supplied `request_id` or generates a fresh UUID.
3. Optionally creates/loads a conversation and appends the user message.
4. Creates a trusted execution context and calls `AgentCore.handle`.
5. Appends the assistant response after AgentCore returns.

The route does not create an `agent_runs` row, persist the generated plan, claim a run lease, persist each step, renew/release a run lease, or write terminal run status.

## 2. Confirmed AgentCore execution behavior
`AgentCore.handle` loads tenant tools, performs RAG, asks Planner for a new plan, evaluates plan guardrails, then dispatches tool steps sequentially. It returns early on dependency failure, missing tool, binding failure, approval, accepted/in-progress, rejected, or failed result. It synthesizes a final response after all tool steps complete.

The planner creates a new `plan_id` for each planning operation. The active AgentCore path does not accept a persisted plan or a resume cursor. Therefore a repeated HTTP request can re-plan and produce a different plan/step sequence even when the caller reuses the same request_id.

## 3. Existing durable primitives and their limits
The branch already contains:
- `agent_runs` and `agent_run_steps` schema foundations.
- `record_agent_run_step` and `get_agent_run_resume_state` service-role RPCs.
- run lease claim/renew/release with fencing tokens.
- `list_recoverable_agent_runs` candidate discovery.
- per-tool idempotency reservations and durable approvals in the dispatcher.

These are useful components and must be reused. The reviewed migrations do not provide a complete active-path run lifecycle merely by existing in source. In particular, step persistence requires an existing tenant-scoped `agent_runs` row, while the active route does not create one. Candidate discovery can only return rows that some producer has already created.

## 4. Important integration constraints
### 4.1 Separate request identity, plan identity, run identity, and tool idempotency
- `request_id`: client/API request identity; caller must reuse it for a retry of the same logical request.
- `run_id`: durable server-generated identity for the execution lifecycle; tenant-scoped and unique.
- `plan_id`: immutable plan snapshot identity; a retry/resume must load the stored plan rather than silently generate a new one.
- `idempotency_key`: per-tool side-effect identity; retain the existing dispatcher fingerprint and durable reservation semantics.

Do not collapse these identifiers into one field.

### 4.2 Persist the plan before the first side effect
After planning and guardrail evaluation, persist a bounded immutable plan snapshot and its fingerprint before dispatching any tool. Persist the approved/blocked guardrail decision and plan version. Do not persist secrets or access tokens in the plan snapshot. A resumed run must use the stored snapshot and revalidate current authorization, tool version/registry state, approval state, and policy before any not-yet-executed side effect.

### 4.3 Create the run atomically and idempotently
A new server-side RPC/service operation is required to create or retrieve a run by (organization_id, request_id) under a unique constraint, returning the same run_id for a duplicate logical request. The RPC must derive actor identity from trusted server context or receive it only from the already authenticated FastAPI layer; never trust model-provided tenant or user fields. It must reject reuse of the same request_id with a different request fingerprint. The exact existing `agent_runs` schema and constraints must be reconciled before designing this RPC.

### 4.4 Claim before dispatch, not after
The active Agent Core execution owner must claim the run before the first external tool action. It must hold and renew the run lease while mutating run/step state. A lease conflict returns a safe in-progress response. A worker that loses or cannot confirm its lease must stop issuing new side effects and must not publish terminal state.

### 4.5 Persist step intent before calling n8n
For each planned tool step:
1. Write a `pending` intent with stable step index, step ID, tool key/version, canonical resolved input snapshot, idempotency key, and workflow ID.
2. Transition to `running` with the active run fencing token before dispatch.
3. Call the existing ToolDispatcher, preserving its durable per-tool idempotency reservation and approval checks.
4. Persist the accepted external execution ID immediately when available.
5. Persist terminal step result only after the dispatcher result is confirmed and the run lease is still valid.

A timeout after n8n accepted a request is an ambiguous outcome. It must be observed and verified; it must not be blindly dispatched again.

### 4.6 Approval is a durable pause, not a completed step
Persist `awaiting_approval` and the approval ID/reference. Do not release the run into a state that candidate discovery treats as runnable unless the approval decision has been recorded and the run is explicitly made claimable. On approval continuation, reload the exact persisted plan and private approval snapshot, revalidate actor/tool/payload/idempotency binding, and resume from the same step.

### 4.7 Conversation message idempotency is not run idempotency
Conversation RPCs deduplicate user/assistant messages by request identity, but they do not guarantee exactly-once AgentCore execution. A retry can avoid duplicate user-message insertion yet still trigger a fresh planning and dispatch path unless a durable run record gates it.

## 5. Recovery candidate lifecycle mismatch to resolve
The candidate query selects runs with status `queued` or `running` and no live lease. The claim RPC also only claims those statuses. The active API path currently does not create or transition such rows. This confirms the producer/consumer wiring gap.

Do not simply insert a run row at the top of the HTTP route and immediately call AgentCore: that would still leave plan identity, pre-dispatch intent, lease ownership, step recording, approval pause/resume, and crash windows unresolved.

## 6. Recommended minimal integration sequence
1. Inspect and reconcile the exact existing `agent_runs` schema, indexes, constraints, RLS, and all source migrations against the live canonical project; do not apply migrations.
2. Define a versioned immutable AgentRunEnvelope: tenant, actor, request fingerprint, request ID, run ID, plan ID, plan snapshot, tool/registry versions, language, and safe conversation reference.
3. Add the smallest server-side create-or-get run operation with request fingerprint conflict protection, using the existing schema where possible.
4. Add persistence interfaces and unit tests first; do not alter ToolDispatcher idempotency semantics.
5. Integrate plan snapshot and run lease around AgentCore's execution loop, with explicit step intent/dispatch/result transitions.
6. Implement deterministic resume from stored plan and step snapshots; do not call Planner again for a resumed run.
7. Add approval pause/resume using existing approval storage.
8. Add tests for duplicate request, changed payload under same request ID, crash before dispatch, crash after external acceptance, timeout/unknown outcome, lease loss, approval continuation, plan immutability, tool version drift, and cross-tenant isolation.
9. Validate on a disposable database and controlled n8n test workflow before any production activation.

## 7. Do not do yet
- Do not add or apply a Supabase migration until canonical schema provenance and compatibility are confirmed.
- Do not activate n8n workflows or enable a recovery scheduler.
- Do not change the current synchronous AgentCore contract in a broad refactor.
- Do not replace SupabaseExecutionPersistence or the dispatcher's durable idempotency/approval path.
- Do not infer that recovery is production-ready from the existence of lease and recovery SQL.

## Evidence boundary
This is a source-level design contract based on the inspected branch files. It does not claim runtime behavior was exercised, that the listed migrations are applied to canonical Supabase, or that all possible external run producers were exhaustively searched across connected systems.
