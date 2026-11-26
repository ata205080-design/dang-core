# Model provider abstraction and routing

DANG exposes one generation contract and keeps provider-specific payloads inside adapters.

Supported adapters:

- Gemini \`generateContent\`
- OpenAI-compatible \`/chat/completions\`
- Local Ollama \`/api/chat\`

The router filters providers by task, language, structured-output capability, output token capacity, organization allowlist, preferred order, and data classification. Restricted data is local-only even if a caller mistakenly enables cloud providers. Organizations may require local-only operation or provide an explicit provider allowlist.

Fallback occurs only for transient transport, timeout, rate-limit, or server failures. Authentication errors, rejected requests, malformed responses and schema errors do not silently fall through to another provider.

Remote endpoints require HTTPS. Plain HTTP is accepted only for exact loopback hosts during local development. Credentials are passed in headers and never added to URLs. Tenant IDs and authorization context are not sent to providers by the adapter contract; the trusted caller supplies only the messages and generation settings required for the task.

Provider capability declarations are configuration, not proof of actual language quality. Production language tiers require benchmark evidence. No provider API key or live endpoint is configured by these source changes.
