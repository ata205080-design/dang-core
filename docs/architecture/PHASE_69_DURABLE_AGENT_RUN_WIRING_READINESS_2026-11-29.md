# Phase 69 — Durable Agent Run Wiring Readiness

Date: 2026-11-29
Branch: `integration/dang-backend-safe-consolidation-2026-11-29`
Scope: trace the Agent Core runtime factory, request identity helper, execution persistence adapter, and run/step SQL contracts.

## Additional findings

1. `build_agent_run_fingerprint()` exists in `apps/api/src/dang/core/run_identity.py`, but the inspected API handler, AgentCore, and runtime factory do not call it. Its tests prove only deterministic hashing, not durable request deduplication.
2. `AgentRunBody.request_id` remains optional. `POST /v1/agent/run` creates a fresh UUID when the caller omits it. The generated value is returned in the response, but cannot protect a client retry that occurs before the response is received.
3. `SupabaseExecutionPersistence` exposes `claim_run`, `record_run_step`, and `get_run_resume_state`; it does not expose a run-creation or request-id lookup operation.
4. `build_agent_core_runtime()` creates this persistence adapter and injects it into `ToolDispatcher` for per-tool idempotency. It does not inject it into `AgentCore` as a run-state repository.
5. The dispatcher derives per-tool idempotency from a planned tool request and the trusted request context. This protects repeated identical tool dispatches when the same request identity and payload are reused; it does not preserve the original planner output or dependency results across a process restart.
6. The versioned migration set in this branch provides step recording, resume-state reads, and atomic run leases. It does not provide a complete, verified run-creation/request-id reservation contract. The original baseline sources that define `agent_runs` are still unavailable in the repository and have not been recovered from a trusted backup.

## Consequence

The current design has durable tool-level idempotency and a separate run recovery foundation, but they are not yet a complete durable Agent Core workflow. Adding only a request header or calling the existing fingerprint helper would not close the gap: the system also needs an atomic tenant-scoped run reservation, immutable saved plan/step snapshots, and an authorized continuation path.

## Required implementation contract (before code wiring)

- A caller-provided stable request identity must be mandatory for side-effecting requests, or the API must expose an explicit idempotency-key contract with defined compatibility behavior.
- A single atomic database operation must reserve or replay the run by `(organization_id, requester_id, request_id)` and compare the canonical run fingerprint. Same identity + same fingerprint returns the same run; same identity + different fingerprint returns conflict.
- The persisted run must own an immutable planner output and ordered step contract, including dependencies, tool version, argument snapshot, idempotency key, approval state, and final response state.
- A worker must claim the run before mutating step state. It must persist `pending` before dispatch, persist `running` before the external call, and persist the exact external execution reference or an ambiguous accepted state immediately after the call.
- Resume must load only the persisted plan and step outputs. It must not call the planner again for a partially executed run or replay an external side effect whose outcome is ambiguous.
- The next-step executor must re-check tenant membership, current tool version, role/permission, approval, quotas, and lease fencing immediately before dispatch.
- Completion and response persistence must be idempotent and fenced by the same run lease.

## Safe next action

Recover the exact baseline migration sources and reconcile them with the live canonical database using read-only catalog evidence first. Then design the missing atomic run reservation contract against the recovered schema, validate it in a disposable database, and only then wire AgentCore behind a disabled-by-default feature gate.

## Safety boundary

- No application source or runtime behavior changed in this phase; this document records the traced contract gaps.
- No Supabase migration was executed and no live database was modified.
- No n8n workflow, credential, schedule, Cloudflare, Neon, payment, secret, production deployment, merge, or PR was changed.
- No Python, Ruff, or SQL runtime test is claimed.
- Phase 69 is an audit/readiness record, not a verified/frozen release.
