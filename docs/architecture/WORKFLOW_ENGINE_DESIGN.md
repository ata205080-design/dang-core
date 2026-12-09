# DANG Workflow Engine — Architecture Contract

Status: IMPLEMENTATION IN PROGRESS (definition, persistence, admission, typed node adapters, and gated runtime composition implemented; worker execution remains disabled)
Scope: `apps/api/src/dang/workflows/` in `map.plan`
Target branch: `feat/dang-durable-runtime-wiring`

## Implementation status

Implemented and covered by tests:
- Bounded immutable definition models, allowlisted node kinds, safe reference grammar, graph validation, deterministic topological ordering, and canonical digest.
- Additive tenant-scoped definition-version, workflow-run, and step-run tables with forced RLS and composite tenant foreign keys; run context digests and bounded step output references are persisted.
- Server-only RPCs for immutable definition admission, tenant/actor/version-bound idempotent run admission, dependency-aware step claim, fenced completion, cooperative cancellation, and conservative expired-lease recovery.
- Supabase RPC repository adapter and a coordinator for definition publication, trusted trigger admission, lease claim, completion, and cancellation.
- Typed node adapters for condition, transform, wait result, terminal, `agent.run`, and `tool.execute`; agent/tool nodes reuse the existing AgentCore and its Harness, approval, ToolDispatcher, and Operations Ledger boundaries.
- Shared FastAPI runtime composition reuses the existing Supabase client, AgentCore, and identity provider. The manual/trusted-event trigger service is composed over the same coordinator and exposed in `RuntimeDependencies`; `DANG_WORKFLOW_ENGINE_ENABLED` defaults to false.
- Privileged `agent.run` and `tool.execute` nodes re-resolve active tenant membership immediately before execution; the current membership role replaces the stale role captured when the workflow was admitted. Revoked membership and identity-provider outages fail closed.
- Transactional workflow lifecycle audit writes through the existing append-only audit table.
- Typed `wait` nodes persist timezone-aware `resume_at` deadlines; a bounded service-role RPC releases due waits exactly once as completed steps, marks the run runnable, and records the completion audit in the same transaction. The release RPC is exposed through the repository/coordinator but is not yet polled by an enabled worker.
- Unit and disposable PostgreSQL tests cover tenant isolation, idempotency, trigger-context requirements, dependency gating, lease fencing, output references, completion, cancellation, audit, safe node mappings, and boundary reuse.

Not implemented or enabled yet:
- Public/API trigger routes and trusted internal event subscriptions. The trigger service itself is implemented and composed; HTTP route contracts remain gated on durable input-context persistence.
- Workflow worker polling, scheduler-driven node execution, approval/operation reconciliation, and end-to-end recovery execution.
- The durable wait deadline and transactional due-release transition are implemented. `workflows/scheduler.py` now provides a separate opt-in APScheduler poller, wired into the shared FastAPI lifespan and runtime; `DANG_WORKFLOW_SCHEDULER_ENABLED=false` by default. It releases due waits only and does not execute downstream workflow nodes. The standalone workflow execution worker and production activation remain unimplemented/disabled.
- Expired-lease recovery is implemented as a bounded service-role RPC: deterministic condition/transform/wait/terminal nodes retry within a fixed attempt budget; expired `agent.run` or `tool.execute` nodes quarantine the whole run as `unknown_outcome`, fence sibling steps, and are never replayed.
- No live migration, deployment, worker activation, or merge has occurred.


## 1. Purpose and boundaries

The workflow engine coordinates tenant-owned, versioned business processes. It is not a second agent loop, tool dispatcher, operation ledger, or outbox.

Existing components remain authoritative:

- **Agent Harness** owns agent request execution, checkpoints, tool-intent journaling, run leases, resume validation, and recovery.
- **ToolDispatcher / approval policy** owns tool authorization, provider routing, approval enforcement, idempotency, and tool-level audit.
- **Operations Ledger / Outbox** owns accepted external side effects, operation leases, retry/dead-letter behavior, and ambiguous-outcome quarantine.
- **Workflow Engine** owns workflow definition validation/versioning, workflow-run coordination, trigger admission, dependency scheduling, and workflow-level state.

A workflow step that invokes an agent must call the existing AgentCore/Harness boundary. A step that causes an external side effect must use the existing typed tool/approval/operation path. Workflow code must never call providers directly, execute arbitrary Python, accept raw SQL, or bypass approvals.

## 2. Definition contract

A workflow definition is a bounded, JSON-compatible declarative DAG. It contains:

- stable tenant-scoped workflow key;
- immutable positive definition version;
- display metadata and enabled state;
- explicit trigger declarations (manual and event initially; scheduled only after a separately gated scheduler exists);
- a finite list of typed nodes with stable node IDs;
- explicit dependency edges;
- typed input/output schemas and bounded configuration;
- risk classification and required tenant roles.

Initial allowlisted node kinds should be deliberately small:

1. `condition` — deterministic comparison over validated prior outputs;
2. `transform` — deterministic, bounded field mapping (no code evaluation);
3. `agent.run` — invoke the existing AgentCore/Harness contract;
4. `tool.execute` — invoke an existing registered tool through authorization/approval/operation boundaries;
5. `wait` — durable delay only; no in-process sleep;
6. `terminal` — explicit success/failure outcome.

Do not add arbitrary HTTP, shell, Python, SQL, MCP, or provider-specific nodes. External integration access must remain a registered tool with its existing policy and egress controls.

Validation must reject duplicate/invalid node IDs, unknown node kinds, missing dependencies, cycles, unreachable nodes, invalid references, oversized definitions, excessive node/edge counts, unsupported schema versions, and undeclared outputs. Execution order must be deterministic.

## 3. Persistence model (additive migration)

Do not repurpose `workflow_registry.config` as execution state. Preserve the existing registry table and its tenant/key uniqueness. The current schema is a registry/configuration row only; its RLS policies allow member reads and owner/admin writes. The legacy external-provider workflow identifier column has already been removed by a forward-only migration. Preserve the existing `credential_ref` field's current semantics and do not resolve it directly in workflow code.

Introduce separate tenant-scoped persistence, after checking every existing migration, RLS policy, grant, and SQL test:

- `workflow_definition_versions`: immutable validated definition JSON, version, digest, creator, and timestamps; unique by organization/workflow/version.
- `workflow_runs`: tenant, workflow/version, trigger kind/reference, actor, idempotency digest, status, bounded input digest, timestamps, and terminal error code; unique tenant-scoped idempotency key.
- `workflow_step_runs`: run/node identity, status, attempt, bounded output digest/reference, error code, and timestamps; unique by run/node.
- Do not create a parallel event table by default. Extend the existing append-only `audit_events` contract with workflow event/target allowlists and bounded metadata. Add a dedicated workflow event table only if the existing audit schema cannot express a required lifecycle or query contract without weakening audit controls.

All tenant-owned rows must have organization-scoped foreign keys and composite uniqueness/FKs where needed to prevent cross-tenant references. Enable and FORCE RLS where consistent with the repository's existing security contract; define explicit policies and grants, default deny. Keep member read and owner/admin definition-management semantics consistent with the existing registry unless a more restrictive contract is justified. Workers use the existing trusted server-side persistence boundary, never a browser/service-role credential.

Use SQL RPCs for atomic state transitions, idempotent admission, step claim/lease fencing, completion, cancellation, and retry scheduling. Each RPC must validate tenant scope and expected prior state. Required audit writes belong in the same SQL transaction as the state change; the current audit table is append-only, with authenticated read and trusted service-role insert only.

## 4. Runtime composition

The workflow engine is a coordinator, not a second execution runtime:

- definition repository loads immutable, tenant-scoped versions;
- validator produces a canonical validated representation and digest;
- run coordinator admits/replays runs idempotently;
- scheduler selects only dependency-ready steps;
- executor maps each allowlisted node kind to an existing application boundary;
- persistence adapter uses the workflow-specific RPC contract;
- event/trigger adapter validates trusted tenant and actor identity before admission.

Use the shared FastAPI runtime/dependency composition. Do not instantiate a second Supabase client, FastAPI app, AgentCore, ToolDispatcher, or operation worker. Keep the existing worker entrypoint as the single process entry; workflow polling is a separate opt-in task composed into its lifespan.

## 5. Reliability contract

- Persist intent/state before executing a node.
- Use tenant-scoped idempotency keys for trigger and step admission.
- Use database leases with token + monotonically increasing generation (fencing); local locks are insufficient.
- A lease loss must stop further state writes and must not cause blind replay of a side effect.
- Retry only explicitly retryable, known pre-effect failures with bounded exponential backoff and jitter.
- Ambiguous side-effect outcomes become quarantined/manual-review states and are never blindly retried.
- A workflow retry must not override the operation ledger's own retry/unknown-outcome decision.
- Cancellation is cooperative and durable; never cancel a destructive operation halfway through merely to stop a worker.
- Enforce per-tenant concurrency, run duration, node count, payload size, retry count, and execution budget limits.

## 6. Authorization, audit, and data handling

- Resolve organization and actor from trusted authenticated context; never accept them from workflow JSON as authority.
- Check membership, role, workflow enabled state, node policy, and current tool permissions at execution time.
- Revalidate permissions before each privileged node; definition-time authorization is not sufficient.
- High/critical workflows require the existing approval path for risky actions.
- Audit definition create/update/enable/disable, run admitted/replayed/started/completed/failed/cancelled, step denied/failed, approval transitions, and manual recovery.
- Audit metadata is allowlisted and bounded. Do not store prompts, secrets, credentials, raw tool arguments/results, or full business payloads in audit.
- Credential references remain opaque references resolved only by existing secret/provider adapters.

### Durable workflow context boundary

- Only an explicitly composed trusted server runtime can supply the context
  codec. Normal application startup does not inject it. Do not send customer
  or staff payloads to this boundary until data classification, minimization,
  retention/deletion policy and approved staging keys are in place.
- Store only selected, bounded JSON objects; do not store credentials, access
  tokens, raw provider/tool payloads, or unrelated conversation transcripts.
- AES-256-GCM encrypts the data before any database call. Authenticated scope
  binds an input to its tenant and idempotent admission key, and an output to
  its tenant, workflow run, node and lease generation. A separate keyed
  commitment stabilizes input identity across randomized encryption and
  encryption-key rotations. Retain the old decryption keys securely only as
  long as needed for rows in scope; commitment-key rotation requires a
  separate versioned migration, not an in-place replacement.
- Private tables and restricted server RPCs keep encrypted context out of the
  browser, public schema tables and audit rows. Run admission and encrypted
  input commit together. Fenced step completion, audit and encrypted output
  commit together; a failed write rolls back the state change.
- A digest-only historical run has no recoverable payload. Expired/ambiguous
  effectful steps must still be quarantined and reconciled with approvals and
  the Operations Ledger; possessing ciphertext never authorizes replay.
- Gate before activation: verify deletion and backup retention, add worker-side
  current membership/relevance enforcement, managed secret rotation and
  independent staging crash/restart tests. No context routes or workers are enabled.

## 7. Trigger and scheduler rollout

Initial release: manual trigger and trusted internal event trigger only.

Scheduled triggers remain disabled until:
- a durable due-time claim RPC and scheduler lease/fencing exist;
- tenant quotas and timezone/DST semantics are tested;
- missed-run and overlap policies are explicit;
- scheduler activation has its own environment gate, default false;
- operational monitoring and recovery runbooks exist.

No public webhook or arbitrary external trigger is included in the first implementation.

## 8. Required tests and release gates

Unit:
- definition schema bounds, deterministic canonical digest, graph validation, cycle detection, and deterministic topological ordering;
- node allowlist and rejection of executable/raw-code fields;
- tenant/actor identity cannot be overridden by definition or event payload;
- executor adapters call only existing AgentCore/tool/operation boundaries.

Disposable PostgreSQL integration/security:
- cross-tenant definition/run/step reference rejection;
- RLS default-deny and grants;
- idempotent trigger/run replay;
- atomic step claim and stale lease-generation rejection;
- crash after persisted intent does not duplicate side effects;
- approval-required node cannot execute without approval;
- operation UNKNOWN_OUTCOME is never re-dispatched;
- audit failure rolls back required state transition;
- cancellation, retry bounds, dead-letter/quarantine, and recovery behavior.

CI must run the new migrations and SQL tests in the disposable PostgreSQL test job, not baseline replay. Run Ruff, unit tests, SQL integration tests, and existing full regression suite. No live Supabase migration is part of this phase.

## 9. Implementation sequence

1. Re-audit all migrations, RLS/grants, workflow registry usage, audit schema, approval path, and operation contracts on the target branch.
2. Finalize SQL state machine and threat model before writing migrations.
3. Add additive migration + SQL regression tests.
4. Add pure definition models/validator and unit tests.
5. Add persistence adapter/RPC contracts and integration tests.
6. Add typed executor adapters and test boundary reuse. **Implemented.**
7. Compose into shared runtime behind `DANG_WORKFLOW_ENGINE_ENABLED=false`. **Implemented; gate remains off by default.**
8. Add opt-in worker polling only after durable wait/retry, operation/approval reconciliation, and expired-lease recovery are implemented and tested.
9. Compose trusted trigger service into shared runtime; add trigger routes only after durable input-context storage and authorization contracts are complete. Update `map.plan`, README/runbook, and PR evidence; keep PR Draft until gates pass.

## 10. Explicit non-goals

No external automation-orchestrator dependency, arbitrary code execution, duplicate agent harness, duplicate outbox, live migration, deployment, secret change, worker activation, or merge is authorized by this design.
