# Cloudflare Worker snapshot — DANG test gateway

Captured: 2026-11-28
Worker: dang-gateway-test
Environment: TEST ONLY
Observed compatibility date: 2026-11-25
Compatibility flags: nodejs_compat
Bindings:
- Hyperdrive DANG_TEST_DB (test database target)
- DANG_GATEWAY_HMAC_KEY (secret binding; value omitted)
- DANG_N8N_WEBHOOK_KEY (secret binding; value omitted)

Important findings:
- JWT issuer and JWKS are hardcoded to a Neon Auth endpoint, not the canonical Supabase Auth project.
- The worker signs a gateway context for a test DB namespace and calls the n8n webhook-test endpoint, not a production webhook.
- The generated securityContext currently passes roles: [] and departmentId: null.
- Worker is a prototype/test gateway, not production-ready.
- Worker source uses a bundled postgres.js adapter split across src modules. The captured worker.js entrypoint alone is not a complete deployable bundle; dependencies must be preserved from the multipart export or rebuilt reproducibly from pinned source dependencies.
- This snapshot is for audit and comparison only. Do not deploy to production.

Secrets are deliberately excluded. Do not put secret values in Git.
