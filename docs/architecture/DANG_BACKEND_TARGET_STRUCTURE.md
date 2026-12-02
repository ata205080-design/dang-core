# DANG Backend Target Structure and Safe Alignment

Status: **Superseded by the user-approved detailed target tree; incremental implementation required**
Date: 2026-11-30
Baseline: `feature/dang-core-google-audio-integration` at `172aa05ad72d381fcc536e43bab54ed1a0e87350`

## 1. Purpose

The canonical detailed target tree and live path-by-path mapping are maintained in [USER_TARGET_TREE_ALIGNMENT_2026-12-01.md](USER_TARGET_TREE_ALIGNMENT_2026-12-01.md). In case of a naming or ownership conflict, that document is the current user-approved target; the existing implementation inventory and migration safeguards in this document remain applicable.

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
├── apps/
│   └── api/
│       └── src/dang/                 # FastAPI application package
├── worker/                           # Separate worker processes; cloud services
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── security/
│   └── fixtures/
├── infra/
│   ├── cloud/
│   │   └── render/                   # Cloud deployment notes/configuration
│   ├── redis/                        # Celery broker infrastructure (TLS/authenticated)
│   ├── deployment/
│   └── monitoring/
├── deploy/
│   └── egress-proxy/                 # Independently deployed Squid proxy artifacts
├── scripts/
├── docs/
│   ├── architecture/
│   └── operations/
├── .github/workflows/
├── .env.example
├── pyproject.toml                    # Root package metadata; installs apps/api/src
├── README.md
└── render.yaml                       # Native Python Render Blueprint
```

The package-level target names and responsibilities are specified in the user-approved architecture tree. New files should be introduced only when an existing module cannot safely own that responsibility.

## 4. Existing implementation inventory and target mapping

The inventory below is based on the actual repository tree at the baseline commit above.

| Target responsibility | Existing implementation to preserve | Alignment status |
|---|---|---|
| Application entrypoint and lifecycle | `apps/api/src/dang/app.py` | Combined app factory/lifecycle; split only after lifecycle tests and import compatibility are in place |
| Core identity and tenant security | `core/security.py`, `core/tenant.py`, `core/permissions.py` delegate to `integrations/supabase_identity.py`; `tools/policy.py`, `tools/egress_policy.py` remain authoritative | Core facades and role checks added; full environment/configuration inventory and remaining integrations are still pending |
| API v1 routing | `api/v1/router.py` aggregates static audio, billing, knowledge, model, privacy, approval and health routers; `agents.py`, `actions.py`, and `runs.py` expose injected router factories | Existing Agent, operation and internal worker routes are extracted with their paths and auth contracts preserved; handoff and durable run APIs remain gated by verified persistence contracts |
| Harness | `core/harness.py`, `core/harness_persistence.py`, `core/durable_run.py`, `core/resume_contract.py` | Existing contracts and checkpoint components; foreground durable-run creation/lease integration remains gated |
| Agent loop and planning | `core/agent.py`, `core/loop_controller.py`, `planner/planner.py`, `planner/bindings.py` | Existing implementation; do not duplicate under a new `agents/` package |
| Guardrails | `guardrails/engine.py`, `tools/policy.py`, identity and execution checks | Existing enforcement points; specialized filters should be extracted only with regression coverage |
| Models and providers | `models/catalog.py`, `models/execution.py`, `providers/*` | Existing model catalog/provider routing; Gemini audio remains under `audio/` |
| Audio | `audio/api.py`, `audio/google.py`, `audio/contracts.py`, `audio/runtime.py` | Existing audio subsystem; keep disabled by default |
| RAG / knowledge | `knowledge/*`, including ingestion, extraction, OCR, embeddings, retrieval, reranking, queue and worker | Existing substantial subsystem; preserve APIs, chunk metadata, vector dimension and tenant filters |
| Conversation memory | `conversations/*` | Existing conversation memory service/store; user and organization long-term memory boundaries need explicit design before expansion |
| Tools and MCP | `tools/*`, `tools/adapters/mcp.py`, `tools/adapters/api.py`, `tools/adapters/local.py` | Existing registry, dispatch, approvals and provider adapters |
| Integrations | `integrations/*`, `tools/adapters/*` | Existing provider adapters; tenant credential vault/OAuth lifecycle is design work, not implemented |
| Automation and integrations | FastAPI async endpoints, httpx async clients, provider-neutral Python dispatcher, operation ledger/outbox, and independently deployable workers | Python-native orchestration is the sole target; Celery/Redis worker runtime and integration hardening remain implementation work |
| Billing | `billing/*` | Existing subscription, metering and Google Play lifecycle modules |
| Audit | Operation ledger, approval and recovery audit records | No dedicated `audit/` package; audit extraction requires preserving append-only semantics and authorization |
| Operations | `tools/operation_ledger.py`, `operation_worker.py`, `operation_scheduler.py`, recovery modules | Existing operation/outbox/recovery subsystem; keep contracts and idempotency behavior |
| Database | `integrations/supabase_rest.py`, `integrations/supabase_identity.py`, `knowledge/supabase_repository.py`, `database/migration_baseline.py`, `supabase/migrations/*` | Persistence is distributed; canonical baseline reconciliation remains a hard gate |
| Schemas/contracts | Domain `contracts.py` files and Pydantic models in existing modules | Distributed by bounded context; do not create a second schema source of truth |
| Worker | `knowledge/worker_main.py`, knowledge worker, operation worker/scheduler, privacy worker, recovery worker | Existing specialized workers; consolidate entrypoints only after lifecycle and deployment behavior are tested |
| Tests | Existing flat `tests/test_*.py` suite | Existing suite; reorganize only with pytest collection/import parity checks |
| Infrastructure | `deploy/egress-proxy/*`, `render.yaml`, `.github/workflows/*`, scripts | Native Python cloud deployment is defined; Redis, workers, proxy and monitoring remain separate infrastructure work |

### Confirmed gaps (not to be papered over with empty files)

1. `core/config.py` now centralizes settings used by the app factory, but a repository-wide environment-variable inventory and migration of all remaining consumers are still pending.
2. App construction and lifespan are currently combined in `dang/app.py`.
3. Existing Agent execution, operation actions, and recovery batch endpoints are now defined in `api/v1/agents.py`, `actions.py`, and `runs.py`; `app.py` only injects their existing runtime services. A dedicated authenticated Handoff API and durable Run read/resume API are not implemented yet.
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
- Exclude all low-code automation platforms; implement orchestration, webhooks, retries, and external API connections directly in Python.
- Use FastAPI async, httpx async clients, Celery/Redis workers, provider-neutral dispatch, durable state, retry/unknown-outcome handling, and approval gates.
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

### Phase 153 follow-up — Core and API v1 alignment

The architecture branch now also includes:

- `core/config.py` with Pydantic Settings, secret-safe fields, explicit runtime validation, and feature-flag parsing that preserves the previous opt-in semantics. `app.py` now reads its application-factory settings through this module instead of direct `os.getenv` calls.
- `core/security.py` and `core/tenant.py` re-export the existing verified Supabase identity and membership contracts; they do not create a second authentication implementation.
- `core/permissions.py` adds deterministic allowlist checks for the existing organization roles.
- `core/exceptions.py`, `core/logging.py`, and `core/tracing.py` add shared exception types, explicit logging setup, async-safe correlation context, and request/trace ID middleware. Correlation IDs are observability data only and do not establish identity.
- `core/dependencies.py` exposes shared FastAPI accessors for the existing Supabase REST client and identity provider.
- `api/v1/router.py` aggregates the existing audio, knowledge, billing, model catalog, privacy, approvals and health routers. Their original route prefixes and auth dependencies are preserved. Existing agent and operation routes remain on the application factory pending extraction.
- `api/v1/health.py` owns the existing `/health` liveness contract.
- New focused tests cover settings semantics, core identity facades, request correlation, router registration, health behavior, lifespan and the ASGI factory.

Validation status: source changes and test files are committed, but this branch has not yet produced a confirmed runner-backed test result. The GitHub commit-run lookup returned no PR-triggered workflow runs for the latest head. Ruff and pytest therefore remain unverified; no passing test claim is made. Keep the PR in Draft.


### Phase 153 follow-up — API route extraction

- Moved the existing `/v1/agent/run` handler into `api/v1/agents.py` and moved its unchanged request model into `schemas/agent.py`.
- Moved `/v1/operations/accept`, operation status, unknown-outcome resolution, and the internal operation worker batch endpoint into `api/v1/actions.py`; request contracts now live in `schemas/tools.py`.
- Moved the internal `/internal/recovery/run-batch` endpoint into `api/v1/runs.py`.
- `app.py` now constructs these routers with the same injected AgentCore, identity provider, conversation services, operation ledger/worker, and recovery runner. Existing route paths, request schemas, authentication checks, response payloads, and internal route visibility are retained.
- Extended route registration tests to cover the extracted endpoints. Existing Agent API and operation endpoint regression tests remain in place.

These are structural extractions only. The internal recovery batch endpoint is not a public durable-run API; authenticated run retrieval/resume and human handoff remain unimplemented until the canonical run-creation/lease contract is safely available. Tests remain unverified pending a usable CI runner.


## 9. Cloud-native deployment update — Docker removed from the target

**This section supersedes the Docker-related entries in Section 3 and the earlier deployment wording in Section 4.** The active deployment target is a native Python cloud service connected directly to GitHub. The developer's local machine does not need Docker, a container runtime, or a local build environment.

The revised deployment-related tree is:

```text
dang-core/
├── apps/
│   └── api/
│       └── src/dang/                 # Existing FastAPI application
├── worker/                           # Separate worker processes; future cloud services
├── tests/
├── infra/
│   ├── cloud/
│   │   └── render/                   # Cloud deployment notes/configuration
│   ├── redis/                        # Only if separately approved and required
│   ├── deployment/
│   └── monitoring/
├── deploy/
│   └── egress-proxy/                 # Proxy artifacts; deploy independently of API
├── scripts/
├── docs/
│   ├── architecture/
│   └── operations/
│       └── RENDER_GITHUB_DEPLOYMENT.md
├── .github/workflows/
├── .env.example
├── pyproject.toml
├── README.md
└── render.yaml
```

Do not add `Dockerfile`, `docker-compose.yml`, or `infra/docker/` to the target structure. Docker is not a required development, CI, build, or deployment dependency.

### Render API service

- Blueprint: repository-root `render.yaml`.
- Runtime: Render native Python runtime (not Docker).
- Build: `python -m pip install --upgrade pip && python -m pip install .`.
- Start: `python -m uvicorn dang.main:create_app --factory --host 0.0.0.0 --port $PORT`.
- Health check: `GET /health`.
- Automatic deploy: commits pushed to the selected branch after linked GitHub CI checks pass.
- Secrets: enter `SUPABASE_URL` and `SUPABASE_SECRET_KEY` in Render's Environment settings; never commit production values.

The root `pyproject.toml` already configures setuptools to install the package from `apps/api/src`. The start command uses the side-effect-free FastAPI factory implemented in `dang/main.py`.

### Deployment scope and safety

The first Blueprint provisions only the stateless HTTP API. It deliberately leaves AgentCore, audio, knowledge ingestion, recovery, operation workers, and schedulers disabled. The Blueprint does not provision Redis, ClamAV, OCR binaries, embedding-model hosting, background workers, or Squid. Each such dependency needs a separate cloud-service design, resource sizing, security review, and acceptance gate before enabling its feature flag.

Supabase remains the approved source of truth; no replacement project or migration is part of this change. Do not store durable user files or model weights on the API service's ephemeral filesystem. Remote-tool egress remains gated until proxy/network isolation is validated.

The service plan in the initial Blueprint is `starter` (paid). A free plan may be selected for a temporary proof-of-concept, with the understanding that free services can spin down after inactivity and are not suitable for dependable production availability.

Operator steps, environment setup, verification, automatic deployment, and rollback are documented in `docs/operations/RENDER_GITHUB_DEPLOYMENT.md`. This architecture change does not itself authorize a production deployment, database writes, external integration activation, or PR merge.


## 10. Durable run identity adapter — Phase 146

The feature branch now contains the additive migration
`20261130120000_dang_durable_run_identity.sql`, the SQL regression test
`supabase/tests/durable_run_identity.sql`, and the Python
`SupabaseDurableRunStore` adapter.

The create-or-get RPC binds the unique tenant/request identity to the authenticated
actor recorded in `agent_runs.user_id` and a versioned SHA-256 request fingerprint.
It checks active organization membership even when invoked with the trusted
server-side Supabase credential. Same actor and same fingerprint replay the
original run; changed actor or fingerprint conflicts; non-members are rejected.
Legacy rows with no fingerprint are not silently upgraded and cannot be replayed
through this new contract.

This adapter is intentionally not connected to `AgentCore.handle` yet. The
canonical baseline SQL sources are still missing, and the GitHub Actions runner
has not successfully executed the new Python or PostgreSQL tests. AgentCore
integration remains blocked until the migration replays on disposable PostgreSQL,
the RPC and adapter tests pass, and concurrent create-or-get is proven with
independent database sessions. No canonical Supabase migration or production
write is authorized by this phase.
