# DANG Backend Target Structure and Safe Alignment

Status: **Architecture baseline — incremental implementation required**
Date: 2026-11-30
Baseline: `feature/dang-core-google-audio-integration` at `172aa05ad72d381fcc536e43bab54ed1a0e87350`

## 1. Purpose

This document establishes the target backend architecture for DANG and the safe migration path from the existing codebase. It is intentionally additive: existing working modules, public contracts, database migrations, tenant boundaries, and tests must remain intact while the architecture is aligned incrementally.

This is not a declaration that every target module already exists or is production-ready.

## 2. Non-negotiable change controls

- Backend repository only. Do not modify the Android app, frontend, website, or dashboard.
- Preserve the existing PR #4 operation-ledger/outbox work and PR #6 Gemini/audio/model-catalog work.
- Do not move or rename existing modules merely to match directory names.
- Do not introduce duplicate implementations or compatibility wrappers without a concrete import/use case and tests.
- Do not invent database tables, RPCs, migration baselines, or repository contracts. Recover and verify the canonical SQL contract first.
- No production database writes, migration application, deployment, external integration activation, or live Google API calls as part of structural alignment.
- Keep remote egress disabled until the Squid proxy is deployed and its network isolation is independently validated. Keep `DANG_EGRESS_POLICY_ENFORCED=false`.
- A module is complete only after implementation, unit tests, integration/security tests where applicable, and verified CI. Documentation or an empty package is not implementation.

## 3. Target package structure

The following is the logical target. It is not an instruction to create empty files or relocate the current package in one large change.

```text
dang-core/
├── apps/api/
│   ├── src/dang/
│   │   ├── main.py
│   │   ├── lifespan.py
│   │   ├── core/
│   │   ├── api/v1/
│   │   ├── harness/
│   │   ├── agents/
│   │   ├── guardrails/
│   │   ├── models/
│   │   ├── knowledge/
│   │   ├── memory/
│   │   ├── tools/
│   │   ├── workflows/
│   │   ├── billing/
│   │   ├── audit/
│   │   ├── operations/
│   │   ├── db/
│   │   ├── schemas/
│   │   └── utils/
│   └── pyproject.toml
├── worker/
│   ├── main.py
│   ├── tasks/
│   └── scheduler.py
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── security/
│   └── fixtures/
├── infra/
│   ├── docker/
│   ├── redis/
│   ├── deployment/
│   └── monitoring/
├── scripts/
├── docs/
├── .github/workflows/
├── .env.example
├── Dockerfile
├── docker-compose.yml
├── README.md
└── render.yaml
```

The package-level target names and responsibilities are specified in the user-approved architecture tree. New files should be introduced only when an existing module cannot safely own that responsibility.

## 4. Existing implementation inventory and target mapping

The inventory below is based on the actual repository tree at the baseline commit above.

| Target responsibility | Existing implementation to preserve | Alignment status |
|---|---|---|
| Application entrypoint and lifecycle | `apps/api/src/dang/app.py` | Combined app factory/lifecycle; split only after lifecycle tests and import compatibility are in place |
| Core identity and tenant security | `integrations/supabase_identity.py`, `tools/policy.py`, `tools/egress_policy.py` | Implemented across domain packages; central facade/configuration is not yet established |
| API v1 routing | `audio/api.py`, `billing/api.py`, `knowledge/api.py`, `models/api.py`, `privacy/api.py`, `tools/approval_api.py`, registered in `app.py` | Existing routers; unified `api/v1/router.py` is not yet present |
| Harness | `core/harness.py`, `core/harness_persistence.py`, `core/durable_run.py`, `core/resume_contract.py` | Existing contracts and checkpoint components; foreground durable-run creation/lease integration remains gated |
| Agent loop and planning | `core/agent.py`, `core/loop_controller.py`, `planner/planner.py`, `planner/bindings.py` | Existing implementation; do not duplicate under a new `agents/` package |
| Guardrails | `guardrails/engine.py`, `tools/policy.py`, identity and execution checks | Existing enforcement points; specialized filters should be extracted only with regression coverage |
| Models and providers | `models/catalog.py`, `models/execution.py`, `providers/*` | Existing model catalog/provider routing; Gemini audio remains under `audio/` |
| Audio | `audio/api.py`, `audio/google.py`, `audio/contracts.py`, `audio/runtime.py` | Existing audio subsystem; keep disabled by default |
| RAG / knowledge | `knowledge/*`, including ingestion, extraction, OCR, embeddings, retrieval, reranking, queue and worker | Existing substantial subsystem; preserve APIs, chunk metadata, vector dimension and tenant filters |
| Conversation memory | `conversations/*` | Existing conversation memory service/store; user and organization long-term memory boundaries need explicit design before expansion |
| Tools and MCP | `tools/*`, `tools/adapters/mcp.py`, `tools/adapters/api.py`, `tools/adapters/local.py` | Existing registry, dispatch, approvals and provider adapters |
| Integrations | `integrations/*`, `tools/adapters/*` | Existing provider adapters; tenant credential vault/OAuth lifecycle is design work, not implemented |
| Workflows | Optional n8n adapter/observer and operation scheduling | No general-purpose workflow engine is established; n8n must remain optional |
| Billing | `billing/*` | Existing subscription, metering and Google Play lifecycle modules |
| Audit | Operation ledger, approval and recovery audit records | No dedicated `audit/` package; audit extraction requires preserving append-only semantics and authorization |
| Operations | `tools/operation_ledger.py`, `operation_worker.py`, `operation_scheduler.py`, recovery modules | Existing operation/outbox/recovery subsystem; keep contracts and idempotency behavior |
| Database | `integrations/supabase_rest.py`, `integrations/supabase_identity.py`, `knowledge/supabase_repository.py`, `database/migration_baseline.py`, `supabase/migrations/*` | Persistence is distributed; canonical baseline reconciliation remains a hard gate |
| Schemas/contracts | Domain `contracts.py` files and Pydantic models in existing modules | Distributed by bounded context; do not create a second schema source of truth |
| Worker | `knowledge/worker_main.py`, knowledge worker, operation worker/scheduler, privacy worker, recovery worker | Existing specialized workers; consolidate entrypoints only after lifecycle and deployment behavior are tested |
| Tests | Existing flat `tests/test_*.py` suite | Existing suite; reorganize only with pytest collection/import parity checks |
| Infrastructure | `deploy/egress-proxy/*`, `.github/workflows/*`, scripts | Existing deployment/security artifacts; Docker/Redis/monitoring scaffolding is not yet a verified runtime |

### Confirmed gaps (not to be papered over with empty files)

1. No unified settings/configuration module covering all environment variables.
2. App construction and lifespan are currently combined in `dang/app.py`.
3. No unified versioned API router module; routers are registered by the app factory.
4. Durable Harness checkpoint contracts exist, but foreground AgentCore does not yet create a verified durable run and lease before execution.
5. Handoff needs an end-to-end implementation and test audit; it must not be inferred from pause/resume types alone.
6. No dedicated workflow engine or scheduler abstraction independent of the existing operation and knowledge workers.
7. No dedicated audit package, though important audit behavior already exists in operation and approval flows.
8. Database repositories and contracts are distributed; canonical baseline SQL sources and run-creation contract must be verified before consolidation.
9. Centralized tracing/metrics and production usage/cost telemetry need further implementation and verification.
10. CI has not yet produced a runner-backed green validation on the referenced PR #6 head; no test pass is claimed.

## 5. Safe implementation sequence

### Phase A — Architecture inventory and boundaries
- Freeze this mapping as the shared target.
- Add a machine-readable module ownership map only after this document is reviewed against the live tree.
- Record public imports, router registration, worker entrypoints, database contracts and test collection before moving code.

### Phase B — Core and application lifecycle
- Extract settings validation and lifecycle composition without changing startup defaults.
- Keep `create_app` compatibility and current router paths.
- Add tests proving startup/shutdown ordering, optional services disabled by default, and fail-closed configuration.

### Phase C — Harness, Agent Loop and Handoff
- Recover canonical `agent_runs` creation/lease SQL contract.
- Wire create-run → acquire-lease → AgentCore → checkpoint → terminal state.
- Implement authenticated resume and human handoff with tenant/actor binding, lease fencing, idempotency and audit.
- Do not treat request IDs as durable run IDs.

### Phase D — Security and model/RAG boundaries
- Consolidate only after proving current guardrail call order and authorization invariants.
- Keep model catalog, task-specific execution eligibility, LLM, audio and embedding adapters separate.
- Preserve RAG tenant filtering, language metadata, source text and embedding dimensions.

### Phase E — Tools, workflows, operations and audit
- Preserve the operation ledger/outbox as the durable operation source of truth.
- Keep n8n optional; API, MCP and local providers must remain independently usable.
- Add workflow orchestration only with explicit contracts, durable state, retry/unknown-outcome handling and approval gates.
- Extract audit interfaces without weakening append-only or tenant-scoped controls.

### Phase F — Database, workers and deployment
- Reconcile exact canonical baseline migrations before any database contract changes.
- Introduce repository facades as adapters over verified existing persistence contracts.
- Consolidate workers only after proving scheduling, leases, shutdown, retries and duplicate-delivery safety.
- Deploy only after proxy/network acceptance tests and CI are green.

## 6. Definition of done

A structural phase is complete only when:
- existing imports and API contracts remain compatible or have explicitly versioned migrations;
- no tenant isolation, authorization, idempotency, approval, audit or egress invariant regresses;
- targeted unit and integration/security tests pass;
- full Ruff and pytest checks pass in a runner-backed CI job;
- changed database contracts have verified migration replay against a disposable database;
- operational defaults remain safe and disabled unless explicitly approved;
- PR diff and rollback path have been reviewed.

## 7. Phase 153 implementation record

On the architecture-alignment branch, the first additive structural changes are now present:

- `dang/lifespan.py` owns the existing FastAPI lifespan context manager and preserves the prior scheduler start/stop order and audio-runtime shutdown behavior.
- `dang/app.py` retains `create_app`, dependency injection, runtime construction and route registration; it delegates only lifecycle management to `build_lifespan`.
- `dang/main.py` exports the existing `create_app` factory as a side-effect-free ASGI factory entrypoint. It does not instantiate the application during import.
- `tests/test_lifespan.py` covers scheduler lifecycle order and the disabled-services case.
- `tests/test_main_entrypoint.py` verifies that the new entrypoint exports the exact existing factory rather than replacing it.

These changes are additive and do not move existing modules. The tests have been authored but are **not yet executed**; no CI pass is claimed.

## 8. Immediate next engineering task

Build a complete environment-variable and startup-dependency inventory before introducing a centralized settings module. Preserve every existing environment variable name, default, validation rule and fail-closed behavior. Then extract settings in small groups with tests; do not bulk-replace `os.getenv` calls across the repository.

After settings are stabilized, introduce a versioned API router while preserving every existing route path, authentication dependency and OpenAPI behavior. Durable Harness and Handoff remain separate critical-path work and must use verified canonical database contracts.
