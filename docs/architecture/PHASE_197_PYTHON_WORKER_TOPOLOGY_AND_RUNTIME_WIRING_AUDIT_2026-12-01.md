# Phase 197 — Python Worker Topology and Runtime Wiring Audit

Date: 2026-12-01
Audited commit: a14c2148f625aa07309b03ffe39890188aa89b9c
Scope: read-only audit of operation outbox worker, handler, scheduler, AgentCore runtime factory, FastAPI lifespan, Celery bootstrap, Render manifest, and the Python-native architecture decision.

## Executive result

The repository has a real Python PostgreSQL/Supabase outbox execution implementation and an opt-in in-process APScheduler path. It is not currently enabled by the Render manifest. The worker is constructed only when Agent Core is enabled and DANG_OPERATION_WORKER_ENABLED is true; the scheduler is separately gated by DANG_OPERATION_SCHEDULER_ENABLED and requires the constructed worker. The FastAPI lifespan starts and stops the scheduler when injected.

Celery remains a second, bootstrap-only queue technology: the inspected factory has no concrete task registration/imports/routes/autodiscovery, and Render has no separate Celery worker service. No evidence supports enabling Celery or introducing it as a second business-operation queue at this stage.

## Exact source findings

### Existing operation execution path

- `apps/api/src/dang/tools/operation_worker.py` implements `OperationOutboxWorker.run_once`: reconcile expired operations, claim one outbox event immediately before processing, claim the associated operation under a fenced lease, validate tenant/operation/worker identity and lease metadata, execute the injected handler, renew operation and outbox leases, persist completion, schedule known-safe retry, and quarantine ambiguous outcomes.
- The worker deliberately claims one outbox event at a time (limit=1) to avoid serial processing after a batch claim causing later leases to expire.
- Handler exceptions, worker cancellation, lost lease, invalid result shape, and sensitive result keys are treated conservatively; ambiguous external side effects are not blindly retried.
- `apps/api/src/dang/tools/operation_handler.py` reloads active membership from Supabase using the persisted organization and actor IDs, reloads the tenant-scoped tool registry entry, checks provider/target identity, then dispatches through the trusted ToolDispatcher.
- `apps/api/src/dang/tools/operation_ledger.py` is the Supabase adapter for durable operation/outbox claims, fencing, lease renewal, completion, retry, and reconciliation. The database, not Redis or APScheduler, owns durable business state.

### Runtime construction and scheduling

- `apps/api/src/dang/core/runtime_factory.py::build_agent_core_runtime` creates the ledger, handler, and `OperationOutboxWorker` only inside the `settings.dang_operation_worker_enabled` branch. It also requires a worker webhook key of at least 32 characters.
- `apps/api/src/dang/app.py` obtains the worker from the constructed AgentCore, builds the operation scheduler using `DANG_OPERATION_SCHEDULER_ENABLED`, and passes it into the lifespan.
- `apps/api/src/dang/tools/operation_scheduler.py` uses APScheduler only as an in-process poll trigger. It has bounded interval/batch size, max_instances=1, coalescing, and calls `worker.run_once`.
- `apps/api/src/dang/lifespan.py` starts the injected scheduler on FastAPI startup and shuts it down on application shutdown.
- The manual internal run-batch endpoint is a separate invocation path protected by its configured worker key. It is not proof of an always-on worker.
- Important dependency chain: Agent Core must be constructed before the operation worker exists; the worker must exist before the scheduler can be built. Enabling only the scheduler fails closed.

### Deployment state

- `render.yaml` declares one Python web service only.
- Render explicitly sets `DANG_OPERATION_WORKER_ENABLED=false` and `DANG_OPERATION_SCHEDULER_ENABLED=false`.
- No dedicated Render operation-worker or Celery-worker process is declared.
- Therefore, the outbox worker/scheduler are implemented and opt-in wired in source, but are not activated by the committed Render deployment manifest.

### Celery state

- `apps/api/src/dang/workers/celery.py` is a guarded CLI entrypoint.
- `apps/api/src/dang/workers/celery_app.py` creates the Celery app with authenticated broker configuration, JSON serialization, ignored results/no result backend, late acknowledgements, worker-loss rejection, and conservative prefetch.
- The inspected Celery package contains no concrete business task module; the app factory does not import/register tasks, define task routes, or configure autodiscovery.
- `tests/test_celery_app.py` verifies configuration only; it does not demonstrate publish/consume, task execution, retries, redelivery, tenant isolation, or worker lifecycle.
- No separate Celery worker process is declared in Render.
- Celery is therefore not a usable task execution topology yet.

## Topology decision

For the existing durable business-operation path, retain one authoritative execution topology:

1. FastAPI accepts and authenticates requests.
2. PostgreSQL/Supabase transactionally persists operation identity and outbox event.
3. The native Python `OperationOutboxWorker` claims the event and fenced operation lease.
4. The handler reloads tenant membership, tool definition, policy and current execution target from trusted server-side sources.
5. The handler executes the tool and persists a terminal/retry/unknown outcome through the durable ledger.
6. APScheduler, if deliberately enabled, is only a local poll trigger; it is not a second queue or state store.

Do not dual-submit the same business operation to both the PostgreSQL outbox and Celery. Do not migrate this outbox workload to Celery unless a separately justified workload requires it and a versioned durable handoff, tenant reload, fencing, idempotency, recovery, and integration-test contract is approved first. Redis must remain transport only, never the source of durable operation state.

## Architectural policy mismatch requiring a separate cleanup gate

The accepted Python-native ADR says low-code workflow engines are excluded. However, the PR changed-file inventory and source tree still contain legacy n8n artifacts, including `apps/api/src/dang/tools/adapters/n8n.py`, `apps/api/src/dang/tools/adapters/n8n_observer.py`, `apps/api/src/dang/tools/adapters/routing.py`, n8n-related tests, and n8n documentation. Earlier phases also introduced an optional n8n provider path. Their presence does not prove a live n8n service is connected, but it does mean the repository is not yet fully aligned with the user's strict no-n8n/no-low-code rule.

Do not delete or silently rewrite these compatibility contracts in this phase: provider identifiers and workflow references participate in durable payloads, fingerprints, approvals, and legacy compatibility. A dedicated removal plan must inventory persisted records, request fingerprints, approval snapshots, tests, and database residue before any removal. The target state remains Python-native only; no new n8n/Make/Zapier integration may be added.

## Readiness matrix

| Area | Finding | Gate |
|---|---|---|
| PostgreSQL outbox + Python worker source | Implemented in source | Source present; runtime not active |
| Tenant membership reload | Implemented in handler | Needs integration proof on disposable environment |
| Fenced operation/outbox leases | Implemented in worker/ledger contract | CI SQL contract passed on audited commit; production schema still blocked |
| Retry and ambiguous-outcome handling | Implemented conservatively | Needs end-to-end integration proof |
| FastAPI scheduler wiring | Implemented and opt-in | Disabled in Render |
| Dedicated operation worker service | Absent | Not deployable as separate process yet |
| Celery task registry | Absent in inspected package | Not ready |
| Celery Redis integration tests | Not established | Not ready |
| Single queue ownership decision | Recommended: PostgreSQL outbox for business operations | No dual dispatch |
| Strict Python-only / no n8n residue | Not fully aligned | Separate compatibility-removal audit required |
| Canonical historical migration recovery | Still blocked | Release blocker unchanged |

## Next implementation gates (not performed)

1. Recover the seven exact historical baseline SQL files byte-for-byte from the original developer workspace or a verified backup. Do not reconstruct them from snapshots.
2. Validate the full historical migration chain and all operation-ledger migrations against disposable PostgreSQL 17 before any canonical database action.
3. Run real disposable PostgreSQL + Redis tests only if a concrete Celery workload is approved; otherwise do not add Celery to the business-operation path.
4. Add an explicit process topology and health/queue-age/dead-letter/unknown-outcome monitoring before enabling the existing Python outbox worker.
5. Design a separate no-n8n residue-removal compatibility plan; preserve old durable identity and approval compatibility until migration/reconciliation is proven.
6. Keep AgentCore Durable Run and Approval Resume disconnected until their dedicated gates pass.

## Safety boundary

This phase is documentation-only. No application source, SQL, migration, database data, grants, RLS policies, secrets, environment settings, Render service, Redis instance, Supabase project, production process, merge, or deployment was changed or activated.
