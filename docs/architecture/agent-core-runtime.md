# Agent Core runtime configuration

The Agent Core runtime is opt-in. Set `DANG_AGENT_CORE_ENABLED=true` only after the Supabase execution migrations, the receiving n8n authentication/authorization contract, model credentials and knowledge services have been configured and tested.

## Active runtime configuration (source-verified)

Required settings:
- `DANG_AGENT_CORE_ENABLED=true`
- `DANG_KNOWLEDGE_ENABLED=true`
- `DANG_LLM_GEMINI_API_KEY` or `GEMINI_API_KEY`
- `DANG_LLM_GEMINI_MODEL` (defaults to `gemini-3.1-flash-lite`)
- `DANG_N8N_WEBHOOK_URL`: HTTPS webhook endpoint
- `DANG_N8N_SHARED_SECRET`: at least 32 characters

Optional setting:
- `DANG_LLM_MAX_OUTPUT_TOKENS`: defaults to `8192`, supported range 1–65536

The current production runtime factory registers **Gemini only**, allows cloud execution, disallows fallback, and rejects local-only settings. Although OpenAI-compatible and Ollama provider adapter classes exist in the repository, they are not registered by the current Agent Core runtime factory. They are extension points, not selectable production providers in this runtime. `DANG_LLM_LANGUAGES`, preferred-provider and provider-allowlist settings are not consumed by this factory.

Restricted-data local-only routing is not currently supported by the active Agent Core factory. Do not configure `DANG_LLM_REQUIRE_LOCAL=true` or `DANG_LLM_ALLOW_CLOUD=false`; startup intentionally fails closed. Any future local/provider-selectable support requires a deliberate architecture change and tests.

## n8n transport authentication (source-verified)

The current `N8nAdapter`:
- requires an HTTPS webhook URL;
- requires a shared secret of at least 32 characters;
- sends the secret in `X-DANG-Gateway-Key`;
- serializes a canonical JSON body, disables redirects, bounds request timeouts, and validates the response schema.

It does **not** currently send `X-DANG-Timestamp` or `X-DANG-Signature`, and does not sign the body with HMAC. The receiving webhook must authenticate the shared-key caller and independently enforce the trusted tenant/actor contract before any side effect. A shared key alone does not establish an end-user identity. This direct FastAPI → n8n path is distinct from the public Cloudflare → n8n HMAC proof path; do not treat them as equivalent.

The adapter tests use an HTTP mock. They verify the header, payload serialization, redirect behavior and response validation, but do not prove that the live n8n webhook accepts the payload or authorizes the actor/tenant.

## Durable execution and approvals

When `SupabaseExecutionPersistence` is configured, the dispatcher uses it for durable idempotency reservations/completion and approval retrieval/snapshot validation. The in-memory idempotency adapter and unavailable approval-store fallback are not used as the production source of truth in those branches. The existing tenant/actor/tool/version/argument fingerprint and immutable approved execution snapshot must be preserved.

## Explicit non-goals of this runtime factory

- It does not activate, publish or modify any n8n workflow.
- It does not register MCP servers or external SaaS connector adapters.
- It does not register OpenAI-compatible or Ollama providers.
- It does not implement a multi-agent supervisor/worker runtime.
- It does not provide API-key lifecycle or customer-facing API management endpoints.

The repository contains optional legacy audio modules behind `DANG_AUDIO_ENABLED`; audio is outside the current text-only DANG product scope. Preserve the existing code until a separate reviewed retirement decision. Do not enable it as part of the text Agent Core rollout.

The language list in configuration or provider capability metadata is not evidence of language quality; production language support still requires benchmark acceptance.
