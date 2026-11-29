# Phase 06 — Agent Core Runtime and Trust-Path Reconciliation
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope
Read-only source review of Agent Core runtime construction, provider routing, planner, dispatcher and n8n adapter. Existing modules are preserved. No runtime configuration, service, workflow, secret or deployment was changed.

## 1. Agent Core composition confirmed
The environment factory constructs:
- Supabase-backed tool registry;
- Supabase execution persistence for approvals, durable idempotency and execution state;
- ToolDispatcher with GuardrailEngine;
- Planner and final response generator using a model router;
- N8nAdapter as the tool executor;
- Knowledge search supplied by the existing KnowledgeRuntime.

The planner is explicitly proposal-only. It validates a bounded JSON plan, references only enabled tools allowed for the caller role, and does not execute tools itself. AgentCore then resolves dependencies/bindings, dispatches steps, and stops on approval, accepted/in-progress, rejection or failure outcomes.

Dispatcher checks tool registration, role/policy, tool version, input schema, actor/tenant-bound fingerprint, durable idempotency reservation, approval request and immutable execution snapshot before invoking the executor. The fingerprint includes tool ID, tool version, organization ID, actor user ID and arguments. This actor binding must be preserved.

## 2. Provider policy — important scope distinction
The provider package contains Gemini, OpenAI-compatible and local Ollama adapters, and ModelRouter supports capability filtering, tenant allowlists, local-only constraints and fallback only for temporary provider failures.

However, build_model_router_from_environment() in the actual Agent Core runtime factory registers exactly one provider: Gemini. It sets an explicit Gemini-only allowlist, cloud enabled, local required false and fallback false. If DANG_LLM_REQUIRE_LOCAL=true or DANG_LLM_ALLOW_CLOUD=false, startup fails with an explicit cloud-only policy error. OpenAI-compatible and Ollama adapters are not active in this runtime factory.

This is consistent with a Google-only runtime policy but inconsistent with the broader provider-selection options described in agent-core-runtime.md. The documentation must not imply that changing environment variables alone activates OpenAI-compatible or Ollama providers.

Decision required before any code change:
- If DANG's approved runtime is Google Gemini cloud-only, retain the factory and correct documentation to mark the other adapters as tested extension points, not currently configurable runtime providers.
- If the product requires user-selectable providers or local-only deployment, this is a deliberate architecture extension requiring a separate compatibility design and tests. Do not silently enable extra providers or weaken the Google-only policy.

## 3. Two n8n trust paths coexist — integration boundary needs a single documented contract
The inspected Agent Core factory constructs N8nAdapter directly with DANG_N8N_WEBHOOK_URL and DANG_N8N_SHARED_SECRET. N8nAdapter sends a POST directly to that URL with X-DANG-Gateway-Key and a canonical JSON body. It does not call the Cloudflare Worker URL and does not attach the Supabase-authenticated Cloudflare proof fields.

Separately, the Cloudflare test Worker has a client-facing /v1/agent/execute route that validates Supabase Auth and active tenant membership, signs a short-lived HMAC proof, and forwards to n8n. The n8n Central Agent draft is configured to verify that proof through Cloudflare /v1/gateway/verify before entering WF-040.

These are two distinct trust paths:
A. API Agent Core → direct n8n webhook using shared header key.
B. Client → Cloudflare Supabase Auth/Gateway → n8n Central Agent → Cloudflare proof verifier → WF-040.

Source review does not prove that both paths share a compatible request envelope, identity provenance, replay/idempotency semantics or workflow target. A shared header secret alone is not equivalent to a verified Supabase identity proof. Do not connect or promote either path until the intended canonical boundary is selected and the envelope/identity contracts are reconciled.

## 4. Minimal safe resolution
1. Keep both existing paths unchanged while inventorying actual callers and deployed URLs.
2. Select one canonical production ingress path. If Cloudflare is the canonical trust boundary, the API runtime should invoke the approved Gateway contract rather than bypass it; this must be designed and tested, not patched by changing a URL.
3. If the direct API→n8n path is intentionally server-to-server, document it as a separate trusted internal path, ensure the API derives TrustedExecutionContext from Supabase Auth/RLS, and require n8n to independently authenticate the server caller and enforce tenant/actor authorization. Do not treat the shared secret as a user identity.
4. Ensure the n8n workflow distinguishes server-originated internal requests from client-originated gateway-proof requests, or normalize both through one authenticated ingress. Reject ambiguous/mixed envelopes.
5. Add contract tests proving tenant/user/role provenance, exact request schema, replay handling, durable idempotency and approval propagation for the selected path.
6. Only after tests pass, consider a small compatibility patch on the integration branch. No live workflow activation or deployment is included.

## 5. Runtime activation prerequisites
- Agent Core and Knowledge runtime are opt-in and require a complete set of server-side environment configuration.
- Agent Core requires HTTPS n8n webhook and a shared secret of at least 32 characters.
- Knowledge runtime currently has its own Gemini key and 1024-dimension embedding contract.
- The API's model router and Knowledge embedding provider have separate configuration paths; do not assume one Gemini key/model setting configures both without checking environment mapping.
- Durable Supabase execution persistence is present; InMemoryIdempotencyStore is passed as the fallback adapter but dispatcher uses SupabaseExecutionPersistence when that persistence is configured.
- _UnavailableApprovalStore is the fallback-only approval store. The inspected dispatcher reads/creates approval records through SupabaseExecutionPersistence when that persistence is configured; do not replace it without evidence.

## 6. Phase 06 gate
| Concern | Finding | Gate |
|---|---|---|
| Agent Core composition | Present in source | Integration test required |
| Planner/executor separation | Planner proposal-only; dispatcher executes | Preserve |
| Durable execution/approval | Supabase persistence injected | Live test not proven |
| Actor-bound idempotency | Fingerprint includes actor + tenant | Preserve |
| Gemini-only runtime policy | Explicitly enforced by factory | Confirm docs/product policy |
| Ollama/OpenAI-compatible adapters | Present, not registered by active factory | Do not imply active |
| Direct API→n8n path | Uses shared header key | Trust contract unresolved |
| Cloudflare→n8n proof path | Separate route and proof validation | Positive path not proven |
| Canonical n8n ingress | Not established | Block release |

## Outcome
Phase 06 is an architecture reconciliation gate, not a rebuild. The key remaining issue is not missing Agent Core or missing n8n; it is proving that the existing API, Cloudflare and n8n paths agree on one trusted identity and execution contract. No production service or existing module was modified.
