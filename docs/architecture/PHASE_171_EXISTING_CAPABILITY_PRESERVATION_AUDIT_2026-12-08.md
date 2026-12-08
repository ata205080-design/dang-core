# Phase 171 — Existing Capability Preservation and map.plan Crosswalk Audit

Date: 2026-12-08
Branch: `feat/dang-durable-runtime-wiring`
Pull request: #33 (open, draft)

## Audit objective

This audit checks the implementation already present in the repository against `map.plan`. The map is treated as the target architecture, not as permission to replace working code or to create empty files solely to match names.

## Repository evidence

- The inspected branch contains 403 tracked files.
- The existing backend is implemented under `apps/api/src/dang`.
- Existing tests cover AgentCore, planner, harness, guardrails, provider routing, conversation memory, knowledge ingestion/retrieval, tools/MCP, durable execution, operation ledger/outbox, billing, privacy/account deletion, and egress policy.
- The earlier CI run on commit `2f53cb96e7bfde79a8206c8290cf5461c5d29f09` reported 874 passed and 3 failed. The failures were test context-manager usage in `tests/test_lifespan.py`; two earlier Router test failures had already been corrected. All four lifespan tests have now been changed to use async context managers. The final verification run for the resulting commit must complete before this is marked green.
- The disposable baseline replay and Squid runtime workflow both passed on the reviewed branch commits. These are bounded checks, not a full production acceptance claim.

## Existing implementation crosswalk

| map.plan area | Existing implementation | Audit disposition |
|---|---|---|
| FastAPI entrypoint and lifecycle | `dang.main`, `dang.app.create_app`, `dang.lifespan` | Present; keep one app composition root. |
| Shared runtime dependencies | `dang.core.dependencies` and app-scoped `RuntimeDependencies` | Added; compatibility aliases remain. |
| Agent Core | `dang.core.agent.AgentCore` | Existing implementation; do not replace with a second AgentCore package. |
| Planner | `dang.planner.planner`, `dang.planner.bindings` | Existing implementation. |
| Harness and loop | `dang.core.harness`, `harness_runtime`, `harness_persistence`, `loop_controller`, durable run/resume/recovery modules | Existing implementation in `core`; path differs from proposed dedicated `harness/` package. |
| Guardrails | `dang.guardrails.engine` | Existing central engine; proposed finer-grained files are not separately present. |
| Model providers and routing | `dang.providers.contracts`, `gemini`, `ollama`, `openai_compatible`, `routing`, `usage` | Existing provider-neutral runtime; no separate `models/` package. |
| Knowledge / RAG | `dang.knowledge` modules for API, ingestion, extraction, OCR, embeddings, retrieval, reranking, queue, workers, evaluation and persistence | Broad implementation exists; map naming differs. |
| Conversation memory | `dang.conversations` contracts, store, service, summarizer, redaction and runtime factory | Existing implementation; no separate `memory/` package. |
| Tools and MCP | `dang.tools` registry, dispatcher, policy, adapters, MCP adapter, approval, idempotency and execution persistence | Existing implementation. |
| Operations | `dang.tools.operation_ledger`, `operation_worker`, `operation_scheduler`, `dang.api.v1.operations`, and SQL migrations | Existing implementation; routes are in a dedicated API module and are included by the single FastAPI composition root. |
| Billing | `dang.billing` service, API, contracts, Google Play and RTDN | Existing implementation. |
| Privacy and deletion | `dang.privacy` API, queue, worker, runner, finalizer, adapters and manifest | Existing implementation. |
| Database access | `dang.integrations.supabase_rest`, domain repositories and `supabase/migrations` | Existing implementation; no single `db/repositories/` package. |
| Workers | Knowledge worker entrypoint, privacy worker and operation worker | Domain workers exist; no unified root `worker/main.py`. |
| Egress and deployment | `deploy/egress-proxy`, workflow checks and deployment documentation | Proxy implementation exists; `infra/cloud/render` and root `render.yaml` are not present in the inspected tree. |
| API v1 composition | `dang.api.v1.router` includes approval, billing (including Google Play RTDN), privacy, knowledge and health; `dang.api.v1.agent` and `dang.api.v1.operations` are separately included by `dang.app.create_app` | All public routers are attached to the same FastAPI application and shared `RuntimeDependencies`; Agent and Operations handlers are not defined in `dang.app`. Consolidating the two routers into the v1 aggregator is optional structural cleanup, not a missing capability. |
| Dedicated audit package | No `dang.audit/` package was found in the inspected tree | Structural gap; audit-event behavior and persistence need a separate source-level review before concluding functionality is absent. |
| Dedicated workflows package | No `dang.workflows/` package was found in the inspected tree | Structural gap; do not assume operation outbox is a full workflow engine. |
| API chat/voice/handoff/integration routers | No separate map-named router files were found | Structural/API gap to evaluate against existing product contracts; do not create placeholders or silently change scope. |
| Configuration/security/tenant split | No separate map-named `core/config.py`, `security.py`, `tenant.py`, etc. | Structural gap; inspect current auth, identity, tenant and policy implementations before any extraction. |

## Preservation rules for follow-up work

1. Existing implementation is the source of truth until an audited migration proves otherwise.
2. A missing map path is not proof that the capability is absent; first trace the current implementation and its tests.
3. Do not create empty modules or duplicate domain services to satisfy the tree.
4. Keep API paths, auth behavior, request/response schemas, RLS, RPC contracts, migration history, and worker safety semantics compatible.
5. Extract routes through dependency-aware router factories and the shared FastAPI runtime; do not move closure-dependent endpoints by copying function bodies.
6. Run the complete Python suite, lint, disposable database migration/RLS tests, and Squid runtime tests after each meaningful change.
7. No live Supabase mutation, deployment, secret change, worker/scheduler activation, or PR merge is authorized by this audit.

## Next audit/fix order

1. Complete the latest CI run and fix any remaining test or lint failures.
2. Keep the route inventory current (path, method, auth dependency, tenant scope, handler owner); if desired, consolidate the existing Agent and Operations routers into the v1 aggregator without changing route contracts.
3. Trace and test shared Identity/tenant/permission enforcement across all existing domain routers.
4. Review the existing GuardrailEngine and AgentCore integration end-to-end; retain the dedicated security classifier and existing Android voice client contract.
5. Review Knowledge, conversation memory, tools/MCP, operations, billing, privacy/deletion and egress as separate capability groups, with tests and SQL/RLS evidence.
6. Only after these checks, decide whether any map path needs a compatibility module, a safe extraction, or a genuinely new capability.
