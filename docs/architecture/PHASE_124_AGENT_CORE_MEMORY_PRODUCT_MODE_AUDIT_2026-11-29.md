# Phase 124 — Agent Core, Conversation Memory, and Product Mode Audit

Date: 2026-11-29
Repository: ata205080-design/dang-core
Audited branch HEAD before report: b77ebb7dad921fe0b42b204e2f60c4a816b4f5e4

## Scope

Read-only review of AgentCore, planner, guardrails, responder, model router, conversation persistence, memory summarization, and the public agent API. No source or database changes were made. Tests were not executed.

## Confirmed implementation

- AgentCore orchestrates tool discovery, optional knowledge retrieval, planning, live guardrail revalidation, tool dispatch, and final response synthesis.
- Planner produces a schema-validated plan, only references tools in the available catalog, limits plans to 12 steps, validates dependencies and JSON-pointer bindings, and keeps response-only steps non-executable.
- Guardrails reload current tool definitions and re-check version, schema, role/permission, and approval requirements immediately before dispatch.
- Final responder treats retrieved documents, conversation history, and tool outputs as evidence rather than instructions.
- Model router supports Gemini, Ollama, and OpenAI-compatible provider adapters, language/task/capability filtering, privacy classification, local-only selection, provider preferences, and controlled fallback.
- Conversation history is user-token-only and tenant-scoped through RPCs. It has request idempotency and optimistic versioned memory updates.
- Conversation context is bounded (up to 40 recent messages); summary refresh begins after a configurable threshold (default 24 messages), redacts common credential patterns, and treats historical messages as untrusted data.
- Agent API authenticates Supabase identity and active organization membership before constructing TrustedExecutionContext. The caller cannot submit role or permissions.

## Product gaps against the universal DANG product goal

1. **Personal-only mode is not represented in the current agent API contract.**
   - AgentRunBody requires organization_id.
   - The route authenticates active membership in that organization before running AgentCore.
   - No personal-scope execution path was verified in this review.
   - This is a product gap for individual users who should not need to create/join an organization to use a personal assistant.

2. **Customer-responder and dual-mode behavior are not explicit API/product modes.**
   - The current route accepts message, language, optional conversation_id, and request_id.
   - No server-owned mode/assistant-profile contract was found in the reviewed route.
   - Modes should be server-authorized configuration, not trusted as raw client permissions.

3. **Model routing is environment-configured, not demonstrably tenant-personalized.**
   - Provider registration and routing policy are built from environment variables.
   - Provider selection can enforce local-only/privacy classification, but no persisted per-user/per-organization model preference or policy resolution was verified in this path.
   - A future tenant policy service must resolve allowed providers, preferred model, data classification ceiling, language, and fallback policy from trusted server-side settings.

4. **Durable execution is currently narrow.**
   - AgentCore uses durable acceptance only when a plan has exactly one tool step with no dependencies.
   - Multi-step plans execute through the synchronous dispatcher path.
   - A plan with dependent steps therefore does not yet have durable step-by-step continuation/recovery semantics.
   - Do not claim full durable multi-step automation until continuation state, dependency checkpoints, approvals, and retry semantics are implemented and tested.

5. **Conversation memory is continuity memory, not a complete user/business knowledge profile.**
   - It stores a bounded summary and recent message history.
   - Organization knowledge is a separate RAG subsystem.
   - Personal preferences, assistant profiles, organization-specific behavior configuration, and cross-conversation user memory are not proven by this memory implementation.

## Recommended sequence

1. Introduce a server-owned subject/scope model that safely distinguishes personal user scope from organization tenant scope without weakening existing organization membership checks.
2. Add explicit assistant profile/mode configuration for personal assistant, customer responder, and combined mode; bind each profile to server-side policy, data scope, and allowed tools.
3. Add tenant/user model policy resolution. Client requests may select only from options allowed by the server policy.
4. Implement durable multi-step execution as a checkpointed operation graph with idempotent step acceptance, dependency outputs, approval gates, lease/fencing, and resumable final synthesis.
5. Define memory layers explicitly: conversation history, user preferences, organization knowledge (RAG), and task/operation state; each needs independent scope, retention, access control, and deletion policy.
6. Add tests for personal user with no organization, organization member isolation, mode switching, tenant model policy enforcement, restricted-data local-only routing, and multi-step crash/retry/approval continuation.
7. Recover canonical migrations before introducing new persistence schema or changing RLS/RPC behavior.

## Safety status

- No source runtime code changed.
- No Supabase migration or database operation executed.
- No policy, billing, external integration provider, worker, or production setting changed.
- No merge or deployment.
- Tests not run; this is a source audit, not a launch certification.
