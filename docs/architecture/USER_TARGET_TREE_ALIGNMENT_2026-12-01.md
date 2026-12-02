# DANG Core — User Target Tree Alignment

- Date: 2026-12-01
- Status: **Canonical target; incremental migration**
- Repository: `ata205080-design/dang-core`
- Working branch: `feature/backend-architecture-alignment`
- Scope: Python backend only

## Decision

The user-provided `dang-core/` tree is the canonical logical architecture target. The backend is code-based Python only: FastAPI async, httpx async clients, Celery workers and Redis broker. All tool execution, workflows, webhooks, integrations, retries, scheduling and automation are implemented in repository-owned Python code. Low-code automation platforms are excluded, including optional adapters, observers, configuration, runtime dependencies and design documentation.

This tree is a target for ownership and boundaries, not permission to create empty files or move all modules in one risky commit. Existing tested behavior, public API paths, persistence contracts, tenant isolation, idempotency and migration history take precedence over cosmetic path matching.

## Mapping from the live repository

| User target | Existing implementation | Alignment |
|---|---|---|
| `dang/main.py` | `apps/api/src/dang/main.py` delegates to `dang.app.create_app` | Keep stable ASGI factory; app composition can be extracted behind compatibility tests |
| `dang/lifespan.py` | `apps/api/src/dang/lifespan.py` | Exists; verify all schedulers/workers and clients have deterministic startup/shutdown |
| `core/*` | `core/config.py`, `security.py`, `tenant.py`, `permissions.py`, `exceptions.py`, `logging.py`, `tracing.py`, `dependencies.py` | Mostly present; add missing exception/dependency facades only when concrete consumers need them |
| `api/v1/*` | `api/v1/router.py`, `actions.py`, `agents.py`, `runs.py`, `health.py`; audio, billing, knowledge and privacy routers live in their bounded contexts | Preserve existing route paths/auth; add integrations/webhooks/chat/voice/handoff only with contracts and tests |
| `harness/*` | `core/harness.py`, `harness_persistence.py`, `durable_run.py`, `resume_contract.py` | Consolidate by bounded responsibility only after approval/checkpoint/resume contracts pass |
| `harness/sandbox/*` | Squid egress policy/proxy and existing execution controls; no complete sandbox runtime package | Not implemented as a general sandbox; design and test isolation before exposing arbitrary code execution |
| `harness/loop/*` | `core/loop_controller.py`, `core/agent.py` | Existing loop and agent runtime; avoid duplicate `agents/loop_controller.py` |
| `harness/errors/*` | `tools/recovery*.py`, operation retry/reconciliation and provider errors | Responsibilities exist in several modules; extract only after behavior mapping |
| `harness/observability/*` | `core/logging.py`, `core/tracing.py`, operation audit/telemetry | Partial; metrics, execution log and diagnostics need explicit contracts |
| `harness/context_management/*` | `conversations/*`, `planner/*`, `core/agent.py` | Conversation memory and prompt context exist; token budget/compaction policies need review |
| `agents/*` | `core/agent.py`, `planner/planner.py`, `planner/bindings.py`, `core/loop_controller.py` | Existing agent lifecycle split across packages; do not duplicate |
| `guardrails/*` | `guardrails/engine.py`, `tools/policy.py`, `core/security.py`, tenant/permission checks | Central engine exists; granular filters are partial and must preserve execution order |
| `models/*` | `models/catalog.py`, `models/execution.py`, `providers/*`, `audio/*` | Existing provider/catalog/audio implementation; target subpackages are logical ownership, not forced moves |
| `knowledge/*` | `knowledge/*` | Substantial RAG ingestion, OCR, embeddings, retrieval, reranking, queue and worker already exist |
| `memory/*` | `conversations/*` | Conversation memory exists; user/org memory separation and retention policy need explicit tenant-bound design |
| `tools/*` | `tools/registry.py`, `dispatcher.py`, `contracts.py`, `approval*`, `idempotency.py`, `adapters/*` | Existing code-native dispatcher; integrations should remain provider-specific Python clients |
| `tools/mcp/*` | `tools/adapters/mcp.py` | Exists under adapter boundary; extract package only if discovery/client/security ownership warrants it |
| `tools/integrations/*` | `tools/adapters/api.py`, `mcp.py`, `local.py`, `integrations/*` | Provider modules exist; GitHub/Slack/Discord/Calendar clients are not yet evidenced as implemented |
| `workflows/*` | `tools/operation_ledger.py`, `operation_worker.py`, `operation_scheduler.py`, outbox and recovery modules | Durable operation execution exists; a general workflow-definition/trigger engine is not yet implemented |
| `billing/*` | `billing/*` | Subscription, metering and Google Play lifecycle exist |
| `audit/*` | Operation ledger, approval and recovery audit events | No dedicated audit package; append-only and tenant-scoped semantics must be preserved if extracted |
| `operations/*` | `tools/operation_ledger.py`, `operation_handler.py`, `operation_worker.py`, `operation_scheduler.py` | Core ledger/outbox/dispatch/reconciliation exists across tools package |
| `db/*` | `integrations/supabase_rest.py`, `supabase_identity.py`, knowledge repositories, `database/migration_baseline.py` | Persistence is distributed; repository abstraction and canonical SQL reconciliation remain gated |
| `schemas/*` | Domain contracts and Pydantic models in bounded contexts | Distributed by domain; do not create a duplicate schema source of truth |
| `utils/*` | Existing utilities distributed across packages | Extract shared utilities only when multiple domains have a stable common contract |
| root `worker/*` | `knowledge/worker_main.py`, knowledge/privacy/recovery/operation worker implementations; `workers/celery.py` and `celery_app.py` | Celery bootstrap exists; actual Celery task definitions, routing and production worker lifecycle remain incomplete |
| `tests/unit,integration,security` | Flat `tests/test_*.py` suite plus `tests/sql` | Reorganization deferred until pytest collection and import parity can be proven |
| `infra/redis` | No production Redis topology/configuration established | Define authenticated TLS Redis, network isolation, persistence/HA and monitoring before production |
| `infra/cloud/render` | `render.yaml`, `infra/cloud/render/README.md` | Native Python Render deployment target exists; separate worker service still needs verified configuration |
| `deploy/egress-proxy` | Existing Squid config and allowlist | Exists; keep egress fail-closed pending independent deployment and runtime evidence |

## Required top-level target

```text
dang-core/
├── apps/api/src/dang/       # FastAPI app and bounded-context Python packages
├── worker/                  # Independently deployable Celery worker entrypoints/tasks
├── tests/{unit,integration,security,fixtures}/
├── infra/{cloud,redis,deployment,monitoring}/
├── deploy/egress-proxy/
├── scripts/
├── docs/{architecture,api,security,database,operations}/
├── .github/workflows/
├── .env.example
├── pyproject.toml
├── README.md
└── render.yaml
```

The detailed module tree supplied by the user is authoritative for intended ownership. Existing modules may remain in their current paths during migration; every move requires import updates, test updates and an explicit rollback path.

## Implementation sequence and gates

### 1. Baseline and structural inventory
- Record the exact PR head, package tree, public imports, router table, environment variables, worker entrypoints and pytest collection.
- Keep PR #7 open, Draft, unmerged and based on `feature/dang-core-google-audio-integration`.
- Keep changes backend-only.

### 2. Application composition
- Separate app factory and lifespan responsibilities while retaining `dang.main:create_app` and existing route contracts.
- Add startup/shutdown, dependency override and fail-closed configuration tests.

### 3. Harness and agent lifecycle
- Map existing harness, planner and agent loop responsibilities into the target boundaries.
- Resolve approval checkpoint persistence and resume identity before connecting AgentCore to Durable Run.
- Do not create a second agent or loop implementation.

### 4. Native Python automation and workers
- Define typed Celery tasks for outbox dispatch, knowledge ingestion, document processing, embedding, workflow execution and scheduled jobs.
- Tasks carry tenant-scoped record IDs and immutable operation references, never credentials or unrestricted payloads.
- Workers re-check authorization/policy, claim fenced database leases, use idempotency keys, renew leases, record terminal/unknown outcomes and support bounded retry/dead-letter handling.
- FastAPI webhook ingress verifies signatures, timestamps, replay protection, payload bounds and tenant binding before enqueueing.
- Use httpx async clients with explicit connect/read/write/pool timeouts, TLS verification, redirect policy, response limits and controlled egress.
- PostgreSQL remains the durable source of truth; Redis is a broker, not a business-state database.

### 5. Domain boundaries
- Align guardrails, models, knowledge, memory, tools, workflows, billing, audit, operations, db, schemas and utils with the ownership table above.
- Preserve API and database contracts. No empty placeholder packages.

### 6. Infrastructure and verification
- Configure isolated authenticated TLS Redis and separate API/worker processes.
- Verify Python quality, unit/integration/security tests, PostgreSQL 17 contracts, Squid runtime and startup/shutdown.
- No production deployment or migrations until the seven missing canonical baseline SQL files are recovered byte-for-byte and the approval lifecycle release gate is resolved.

## Current truthful status

- Existing code covers many target domains, but the repository does not yet match the full target tree.
- Celery dependency, app factory and opt-in worker CLI bootstrap have been introduced; complete task wiring and independent worker deployment are not complete.
- General sandbox, full harness subpackages, complete workflow engine, dedicated audit/db repository layers, all named SaaS integration clients and test-folder reorganization are not claimed implemented.
- This document records the implementation target and mapping; it is not a completion certificate.
