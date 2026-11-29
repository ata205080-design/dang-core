# Phase 11 — Agent Core, Provider, MCP and API Surface Audit
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope and safety
Read-only source inventory of the current FastAPI application, Agent Core composition, tool registry/dispatcher, provider adapters, approval APIs and repository modules. One documentation correction was made to `docs/architecture/agent-core-runtime.md` to match the inspected runtime factory. No application source, database, n8n workflow, Worker, secret, billing or production configuration was changed.

## 1. Agent Core composition — present
The current runtime composes:
- Supabase tenant-scoped tool and workflow registry;
- Gemini-only Planner and final responder;
- GuardrailEngine;
- ToolDispatcher with JSON Schema validation, tenant/role policy, actor-bound fingerprinting, durable Supabase idempotency and approval snapshot checks;
- tenant-scoped RAG search;
- optional conversation memory through a separate feature flag.

The API exposes `POST /v1/agent/run`, authenticates the Supabase bearer token, validates active organization membership and creates a TrustedExecutionContext from the authenticated identity. This is a meaningful existing core; do not rebuild it.

## 2. Provider adapters — adapters exist, runtime registration is narrower
Repository code contains Gemini, OpenAI-compatible and Ollama provider adapters plus a generic ModelRouter. However, `build_model_router_from_environment()` registers only Gemini, sets an explicit Gemini allowlist, allows cloud, disables fallback and rejects local-only settings. Environment variables for language allowlists, provider preferences and OpenAI/Ollama endpoints are not consumed by this factory.

The runtime documentation was corrected to describe the actual active behavior. No provider runtime code was changed. If user-selectable providers or local models are required, treat that as a planned architecture extension, not as an already completed capability.

## 3. Tool registry and integrations
The current SupabaseToolRegistry reads enabled, tenant-scoped rows from `tool_registry` and `workflow_registry`, intersects tool/workflow role allowlists, checks risk-level consistency and requires closed JSON input schemas. Tool execution is routed through N8nAdapter.

No MCP server registry/client/transport or MCP tool adapter was found in the inspected `apps/api/src/dang` source tree. No Slack, Telegram or Instagram connector adapters were found there either. Existing n8n workflows may orchestrate individual services, but that is not equivalent to a centrally governed MCP/connector lifecycle in Agent Core.

## 4. Multi-Agent capability
The inspected Agent Core is a single orchestrator: one Planner proposes an execution plan, GuardrailEngine evaluates it, and ToolDispatcher executes approved tool steps. No supervisor/worker agent registry, inter-agent message contract, delegated task ownership, agent-to-agent authorization, budget/loop limits or multi-agent orchestration module was found in the inspected source tree.

This is not a reason to replace the current Planner/AgentCore. Multi-Agent should be a later additive module behind the existing trusted context, guardrails, durable execution and approval boundaries.

## 5. API management surface
The FastAPI application currently registers approval, audio, billing, privacy and knowledge routers, plus the agent run endpoint and conversation-related routes. No separate customer-facing API management module was found for issuing/revoking API keys, key scopes, per-key quotas, API usage analytics, webhook subscription management or developer self-service. This is an identified product capability gap, not evidence that the existing API routes are missing.

## 6. Existing approval/idempotency wiring clarification
The runtime factory passes an unavailable fallback ApprovalStore and an in-memory idempotency adapter to ToolDispatcher, but also injects `SupabaseExecutionPersistence`. Source inspection of `ToolDispatcher.dispatch` confirms that when persistence is configured it calls `SupabaseExecutionPersistence.get_approval`, `get_approval_execution_snapshot`, `reserve_idempotency` and `complete_idempotency`; the fallback in-memory branches are bypassed. The earlier conclusion that production approval resumption is impossible solely because of `_UnavailableApprovalStore` would be incorrect. Preserve this branch behavior.

## 7. Text-only product scope and legacy audio
The repository still contains audio modules and the FastAPI app includes the audio router; runtime construction is controlled by `DANG_AUDIO_ENABLED`. The current DANG product scope remains text-only. Do not remove legacy audio code or enable audio as part of this phase. A separate inventory and explicit retirement decision would be needed before any deletion.

## 8. Repository visibility limitation
The connected GitHub account currently exposes only `ata205080-design/dang-core` in the inspected owner-filtered repository listing. No Android/mobile app repository was visible through that account connection. Therefore, this phase cannot claim that the approval inbox, API integrations or DANG mobile screens are connected. The client repository must be made accessible or identified before client integration can be audited.

## 9. Ordered implementation sequence
1. Complete backend and Gateway/n8n trust-contract alignment, including a positive disposable-tenant E2E and safe executor adapter contract.
2. Complete approval lifecycle integration through the existing FastAPI/Supabase approval source of truth; then verify the mobile inbox/decision client once its repository is accessible.
3. Complete durable run/queue/recovery/audit integration using existing Supabase persistence rather than creating parallel stores.
4. Only after the execution foundation passes its gate, add MCP as a governed tool adapter/registry with tenant scopes, role policy, schema validation, approval classification, timeouts, audit and idempotency.
5. Add external connectors (Slack, Telegram, Instagram) through that same governed integration boundary.
6. Add Multi-Agent orchestration as an additive supervisor/worker layer, preserving the existing Agent Core as the trusted execution substrate.
7. Add API Management (key lifecycle, scopes, quotas, usage, webhooks) after auth, billing and metering contracts are reconciled.

## Gate
| Capability | Evidence | Status |
|---|---|---|
| Single Agent Core planner/executor | Source modules and runtime factory | Present |
| Tenant tool/workflow registry | Supabase registry + role/risk/schema checks | Present |
| Gemini provider runtime | Explicit factory registration | Present |
| OpenAI-compatible/Ollama runtime selection | Adapters only; not registered | Not active |
| MCP runtime | No MCP module in inspected API source | Not present |
| Slack/Telegram/Instagram API adapters | No adapters in inspected API source | Not present |
| Multi-Agent supervisor/worker | No orchestration module found | Not present |
| API key management | No dedicated management router found | Not present |
| Mobile approval UI | Mobile repo not visible to connected GitHub | Unverified |
| Existing audio code | Optional legacy module retained | Out of current scope |

## Outcome
The existing Agent Core and governed tool dispatch foundation are present and should be preserved. The next implementation phase remains execution trust and end-to-end readiness; MCP, connectors, Multi-Agent and API Management must follow in that order. Documentation drift in the Agent Core runtime guide has been corrected. No application runtime or production resource was changed.
