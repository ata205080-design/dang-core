# DANG Celery Runtime Readiness Audit

Date: 2026-12-01
Audited commit: ff28fa104eccb643580995018b9e2ac55f219ce2
Scope: read-only source audit of the Celery entrypoint/factory, worker package, runtime deployment manifest, operation outbox, and relevant worker tests.

## Executive result

Celery is present as a Python dependency and has a guarded CLI entrypoint plus a security-conscious application factory. The inspected Celery path is configuration/bootstrap only; it does not yet demonstrate a registered task execution path or a separately deployed Celery worker. The repository already has distinct Python worker implementations and an opt-in APScheduler polling path for selected queues. PostgreSQL/Supabase remains the durable business-state authority; Redis is configured as a Celery broker only.

This audit does not enable Celery, start a worker, change deployment settings, execute migrations, or modify runtime code.

## Evidence observed

### Celery bootstrap

- `apps/api/src/dang/workers/celery.py` exports the CLI app only when `DANG_CELERY_ENABLED=true` and an authenticated broker URL is configured.
- `apps/api/src/dang/workers/celery_app.py` creates Celery with `backend=None`, JSON-only serialization, ignored task results, late acknowledgement, reject-on-worker-loss, prefetch multiplier 1, startup broker retry, persistent delivery, and a one-hour Redis visibility timeout.
- Remote Redis URLs must use TLS (`rediss://`); broker URLs must include username and password.
- `pyproject.toml` includes `celery[redis]` and APScheduler.
- The inspected `apps/api/src/dang/workers/` directory contains only `celery.py` and `celery_app.py`. The app factory does not declare task imports, task routes, or autodiscovery in the inspected source.
- `tests/test_celery_app.py` verifies broker URL restrictions and core Celery configuration. It does not prove task registration, task execution, retry behavior, worker shutdown, or a live Redis round trip.

### Existing native worker paths

- The operation outbox has a Python `OperationOutboxWorker` that claims PostgreSQL-backed outbox events, claims fenced operation leases, renews leases, executes an injected handler, schedules known-safe retries, and quarantines ambiguous outcomes.
- The operation outbox architecture document describes an opt-in APScheduler job hosted by FastAPI. The scheduler triggers `OperationOutboxWorker.run_once`; the database outbox and leases remain authoritative.
- Knowledge ingestion and recovery also have separate Python worker modules and dedicated tests. Their runtime activation and deployment need separate verification.
- `render.yaml` currently defines only the API web service. Operation, knowledge, and other optional worker/scheduler flags are set to false. No standalone Render Celery worker service is declared in the inspected manifest.

## Gaps and risks

1. **No evidenced Celery task registry:** the inspected Celery factory does not import/register concrete task functions or configure task discovery/routes. A worker could start but still have no intended business tasks available.
2. **No separately declared Celery process:** the current Render manifest defines only the API service; there is no dedicated worker service command or process-level health/monitoring contract.
3. **Two queue execution approaches coexist:** PostgreSQL outbox + native Python workers/APScheduler are already present, while Celery is a separate broker-based bootstrap. The intended ownership boundary and task routing are not yet documented end-to-end.
4. **No demonstrated durable task handoff contract:** Redis is non-authoritative and Celery results are disabled, which is consistent with the target architecture, but each task still needs a durable PostgreSQL job/run identity, idempotency key, tenant binding, lease/fencing strategy, and recovery behavior before external side effects.
5. **Operational acceptance is incomplete:** the inspected Celery tests are configuration-only. No evidence was found in the inspected files for Redis integration tests, task execution/acknowledgement tests, worker-loss redelivery tests, queue isolation, graceful shutdown, or Render worker health checks.
6. **Activation must remain off:** do not enable `DANG_CELERY_ENABLED` or add a live worker process until the task registry, durable handoff, security controls, deployment topology, and acceptance tests are implemented and reviewed.

## Recommended implementation order (not performed)

1. Decide whether Celery is required for a workload that cannot be handled by the existing PostgreSQL outbox + native worker pattern. Avoid introducing a second competing business queue.
2. If Celery is retained, define a small explicit task registry and task routing; task payloads should carry only durable identifiers, never trusted tenant/actor authorization claims.
3. On task execution, reload tenant, actor, operation, and permissions from PostgreSQL; validate schema and policy server-side; acquire a durable fenced lease before any side effect.
4. Make task handlers idempotent and safe under at-least-once delivery. Treat Redis as transport only; persist status, retries, dedupe, and audit in PostgreSQL.
5. Add disposable Redis + PostgreSQL integration tests for publish/consume, duplicate delivery, worker kill/restart, lease expiry, retry exhaustion, stale worker fencing, tenant isolation, and graceful shutdown.
6. Add a separate Render worker service only after the above tests pass. Keep the service disabled until explicit release approval; add health, queue-age, failure, and dead-letter monitoring.
7. Document which workloads use Celery and which remain on the existing outbox/APScheduler workers; do not dual-submit the same operation.

## Gate status

- Source audit: complete for the files listed above.
- Celery task execution proof: not established.
- Separate Render worker deployment: absent from inspected `render.yaml`.
- Redis/PostgreSQL integration test proof: not established by the inspected Celery test file.
- Production activation: not authorized and remains disabled.
- Canonical Supabase migration baseline recovery: still blocked independently; this audit does not unblock Phase 192 PostgreSQL 17 migration-chain validation or Approval Resume implementation.

## Safety boundary

This commit is documentation-only. No application code, SQL, migration, environment setting, Render service, Redis instance, Supabase project, or production workload was changed.
