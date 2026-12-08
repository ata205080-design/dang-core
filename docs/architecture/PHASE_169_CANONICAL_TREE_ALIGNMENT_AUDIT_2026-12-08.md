# Phase 169 — DANG Core Architecture Alignment Map

Date: 2026-12-08
Branch: `feat/dang-durable-runtime-wiring`
Reference: user-provided canonical target tree
Status: READ-ONLY ARCHITECTURE AUDIT; implementation migration not started.

## Governing rule

The user-provided tree is the target architecture. Existing implementations must be mapped before moving or replacing them. No module, endpoint, capability, database contract, or test may be removed merely to make the tree look aligned. Prefer additive adapters, compatibility imports, and small independently tested migrations. The Android client remains a lightweight UI/API client; AI inference, security decisions, RAG processing, document extraction, and orchestration belong on the backend.

## Verified current implementation

| Target domain | Verified current location | Status / action |
|---|---|---|
| API application and lifespan | `apps/api/src/dang/app.py` | FastAPI app, lifespan and route registration are currently centralized here. Split into `main.py`, `lifespan.py`, and `api/v1/*` only after route-contract tests exist. |
| API routes | `dang.app`; routers imported from `dang.billing.api`, `dang.knowledge.api`, `dang.privacy.api`, and approvals router | `POST /v1/agent/run` is defined inline. No verified `api/v1/chat.py` or `voice.py` at the target paths. Preserve existing URLs during extraction. |
| Identity / tenant boundary | `dang.integrations.supabase_identity`, `dang.integrations.supabase_rest` | Supabase identity and user-token/RLS-aware REST access exist. Map these to `core/security.py`, `tenant.py`, and `permissions.py` through adapters; do not duplicate auth logic. |
| Agent core | `dang.core.agent.AgentCore` | Existing execution core; durable dependencies are now injected behind the opt-in gate. |
| Agent planning | `dang.planner.*` | Planner implementation exists outside the proposed `agents/` package. Map before relocating. |
| Harness lifecycle | `dang.core.harness`, `dang.core.harness_runtime`, `dang.core.loop_controller` | Lifecycle, runtime events, loop control and context contracts exist in legacy package paths. |
| Durable harness | `dang.core.durable_run`, `durable_step_journal`, `durable_resume`, `durable_recovery`, `harness_persistence`, `resume_contract` | Durable lifecycle primitives exist. Phase 168 wires the dependency set behind `DANG_DURABLE_HARNESS_ENABLED=false` by default. Production enablement is not approved. |
| Tool execution | `dang.tools.registry`, `dispatcher.py`, `contracts.py`, `policy.py`, `approvals.py`, `idempotency.py`, `adapters/{local,api,mcp,routing}.py` | Provider-neutral tool path exists. legacy automation-provider references require a separate source-level audit; do not infer their removal from this mapping. |
| Recovery | `dang.tools.recovery*`, `recovery_runtime.py`, `supabase_execution_persistence.py` | Recovery planner/observer/persistence components exist. Unknown external outcomes must remain fail-closed and must not be blindly replayed. |
| Guardrails | `dang.guardrails.engine`, `dang.tools.policy` | Plan/tool authorization exists. The full proposed split (input filtering, injection classifier, PII, output filtering, tenant isolation) is not yet verified as separate modules. |
| Knowledge / RAG | `dang.knowledge.runtime`, `runtime_factory.py`, `ingestion.py`, `ocr.py`, plus queue/repository/retrieval modules | Backend ingestion and retrieval pipeline exists. Validate extraction, OCR, chunking, embeddings, hybrid search, reranking and citations individually before marking complete. |
| Conversation memory | `dang.conversations.service`, `store.py`, `runtime_factory.py` | Conversation storage/memory service exists under a different package. User and organization memory boundaries/retention need separate evidence. |
| Billing | `dang.billing.api`, `dang.billing.service` | Billing API/service exists. Plans, subscriptions, metering, limits and Google Play verification still require submodule-level audit. |
| Operations / outbox | operation ledger, operation worker/dispatcher, scheduler wiring in `dang.app` | Existing operational execution path. Keep distinct from agent tool journal and verify reconciliation semantics. |
| Database access | `dang.integrations.supabase_rest` and domain repositories | No verified unified `dang.db` package at the requested paths. Map repository ownership and RLS assumptions before moving. |
| Egress control | `deploy/egress-proxy/squid.conf`, `allowed_domains.example.txt` | Squid policy assets exist. Runtime test success does not prove OS/container sandbox isolation. |
| Tests and architecture docs | `tests/test_*.py`, `docs/architecture/*` | Extensive Python unit/integration tests and phase records exist. Add tests for every structural extraction and compatibility route. |

## Target paths not yet verified at the exact requested location

The following are not confirmed at the exact paths in the proposed tree. This is not proof that equivalent functionality does not exist elsewhere:

- `apps/api/src/dang/main.py`, `lifespan.py`, `core/config.py`, `core/security.py`, `core/tenant.py`, `core/permissions.py`, `core/dependencies.py`
- `apps/api/src/dang/api/v1/{router,chat,voice,actions,agents,runs,handoffs,integrations,webhooks,health}.py`
- Dedicated `agents/` package and the proposed top-level `harness/` package/subpackages
- Dedicated `guardrails/{input_filter,prompt_injection,output_filter,pii,permissions,tool_policy,tenant_isolation,security_classifier}.py`
- Dedicated `models/` provider, LLM, audio and embedding packages
- Dedicated `memory/`, `workflows/`, `audit/`, `db/`, and `schemas/` packages
- `worker/main.py`, worker task modules and `worker/scheduler.py`
- `infra/cloud/render`, Redis, deployment and monitoring configuration
- Exact requested `apps/api/pyproject.toml` (root-level packaging may be used instead; inspect root config before changing packaging)

## Required migration sequence

1. Inventory every current file, exported symbol, route, environment variable, database RPC/table, worker, and test.
2. Produce a symbol-level source-to-target map; mark each item as implemented, partial, missing, duplicate, or deprecated.
3. Freeze public API contracts and add compatibility tests before extracting `app.py`.
4. Extract app/lifespan/router modules without changing endpoint paths, auth dependencies, response schemas, or startup/shutdown behavior.
5. Consolidate core identity, tenant and permission dependencies without duplicating RLS enforcement.
6. Move AgentCore/planner/harness code using compatibility imports; retain durable feature gate off until database and provider-evidence checks pass.
7. Split guardrails and model providers only after each existing check and provider contract has test coverage.
8. Keep knowledge ingestion and indexing in backend workers; verify tenant-scoped retrieval and document ACL parity.
9. Separate conversation/user/org memory only with explicit isolation and retention tests.
10. Add tool/MCP integrations, workflow orchestration, audit, billing, DB repositories and schemas incrementally.
11. Add worker/Redis/monitoring/deployment modules only where a real runtime dependency exists; do not create empty placeholder files.
12. Run unit, integration, security, migration, egress, API compatibility and Android client contract tests after each slice.

## Phase 168 verification snapshot

- Durable runtime injection is opt-in; default remains disabled.
- CI for commit `1c6dd1ec5e3779c1ceed9f9842830f11caaab704`: Python Quality — success; Squid Egress Proxy Runtime — success.
- These workflows do not prove live Supabase RPC/RLS compatibility, provider-specific external execution evidence, production readiness, or Android APK correctness.
- No merge, deployment, live migration, secret change, or worker/scheduler activation is authorized by this document.

## Acceptance rule

A target module is not "complete" because an empty file or folder exists. It is complete only when its responsibility, dependencies, API contract, authorization boundary, persistence model, failure/recovery behavior, observability, and tests are evidenced. The final architecture must remain light on Android and backend-owned for AI and business execution.
