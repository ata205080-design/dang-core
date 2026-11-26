# Agent Core runtime configuration

The Agent Core runtime is opt-in. Set \`DANG_AGENT_CORE_ENABLED=true\` only after the Supabase execution migrations, n8n webhook verification, model providers and knowledge services have been configured.

Required settings:

- \`DANG_AGENT_CORE_ENABLED=true\`
- \`DANG_KNOWLEDGE_ENABLED=true\`
- \`DANG_LLM_LANGUAGES\`: explicit comma-separated language codes, for example \`fa,en,ar\`
- At least one model provider:
  - Gemini: \`DANG_LLM_GEMINI_API_KEY\` and \`DANG_LLM_GEMINI_MODEL\`
  - OpenAI-compatible: \`DANG_LLM_OPENAI_BASE_URL\` and \`DANG_LLM_OPENAI_MODEL\`; API key is optional for trusted local endpoints
  - Ollama: \`DANG_LLM_OLLAMA_BASE_URL\` and \`DANG_LLM_OLLAMA_MODEL\`
- \`DANG_N8N_WEBHOOK_URL\`: HTTPS webhook endpoint
- \`DANG_N8N_SHARED_SECRET\`: at least 32 characters

Optional model policy:

- \`DANG_LLM_PREFERRED_PROVIDERS\`: ordered comma-separated provider IDs
- \`DANG_LLM_ALLOWED_PROVIDERS\`: provider allowlist
- \`DANG_LLM_ALLOW_CLOUD\`: default \`true\`
- \`DANG_LLM_REQUIRE_LOCAL\`: default \`false\`
- \`DANG_LLM_MAX_OUTPUT_TOKENS\`: default \`8192\`

Restricted data is local-only regardless of the general cloud setting. The language list is a routing configuration, not evidence of language quality; production language support still requires benchmark acceptance.

The n8n adapter signs the exact JSON request body with HMAC-SHA256 using \`X-DANG-Timestamp\` and \`X-DANG-Signature\`. The receiving n8n workflow or gateway must verify the signature, enforce a short timestamp window, and reject replayed requests before this runtime is enabled. This code does not activate, publish or modify any n8n workflow.

Supabase execution persistence is used for durable idempotency and approvals. The in-memory idempotency adapter is only a dispatcher fallback and is not the production source of truth while Supabase persistence is configured.
