# Agent Core runtime configuration

Agent Core is an opt-in FastAPI runtime. Enable it only after the canonical Supabase configuration, model provider, knowledge runtime, and required database contracts have been verified.

## Required settings

- `DANG_AGENT_CORE_ENABLED=true`
- `DANG_KNOWLEDGE_ENABLED=true`
- `DANG_LLM_LANGUAGES`: explicit comma-separated language codes, for example `fa,en,ar`
- At least one model provider:
  - Gemini: `DANG_LLM_GEMINI_API_KEY` and `DANG_LLM_GEMINI_MODEL`
  - OpenAI-compatible: `DANG_LLM_OPENAI_BASE_URL` and `DANG_LLM_OPENAI_MODEL`; API key is optional only for trusted local endpoints
  - Ollama: `DANG_LLM_OLLAMA_BASE_URL` and `DANG_LLM_OLLAMA_MODEL`

## Tool execution

- Local tools are explicit server-code callables registered at runtime. Tenant configuration and model output cannot select Python imports, modules, or arbitrary callables.
- Remote API and MCP tools are optional and use tenant-scoped, server-resolved target references from `DANG_API_TARGETS_JSON` and `DANG_MCP_TARGETS_JSON`.
- Remote targets require `DANG_EGRESS_POLICY_ENFORCED=true` and an explicit `DANG_EGRESS_PROXY_URL`. Keep the attestation false until the proxy's deployed ACL and connection-time destination controls have been independently verified.
- The only supported execution providers are `local`, `api`, and `mcp`. Missing or unconfigured targets fail closed; there is no implicit fallback.

## Model policy

- `DANG_LLM_PREFERRED_PROVIDERS`: ordered comma-separated provider IDs
- `DANG_LLM_ALLOWED_PROVIDERS`: provider allowlist
- `DANG_LLM_ALLOW_CLOUD`: default `true`
- `DANG_LLM_REQUIRE_LOCAL`: default `false`
- `DANG_LLM_MAX_OUTPUT_TOKENS`: default `8192`

Restricted data remains subject to the local-only policy regardless of general cloud settings. A configured language list is not evidence of language quality; each supported language still requires benchmark acceptance.

Supabase execution persistence is the durable source of truth for approvals, idempotency, and operation state. In-memory stores are test-only fallbacks and must not be treated as production persistence.
