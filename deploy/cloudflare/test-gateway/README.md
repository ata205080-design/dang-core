# DANG test gateway source snapshot

Captured from Cloudflare Workers script content API on 2026-11-28.

## Authoritative source export

- `bundle-2026-11-28.json` is the immutable capture of the live test Worker source as observed on 2026-11-28 (16 files).
- `worker.js` is the updated PR-branch entrypoint; it is ahead of the live Worker and must not be described as deployed.
- `wrangler.toml` is test-only configuration, including a not-yet-provisioned SQLite Durable Object export for replay protection.
- No secret values are included.

## Local Supabase-auth test configuration

Copy `.dev.vars.example` to `.dev.vars` and supply the test environment values out of band.

Required bindings:
- `DANG_SUPABASE_URL`: canonical Supabase project URL.
- `DANG_SUPABASE_PUBLISHABLE_KEY`: publishable key used with the user's bearer token for Auth and RLS-protected PostgREST calls.
- `DANG_GATEWAY_HMAC_KEY`: 32-byte hexadecimal HMAC key.
- `DANG_N8N_WEBHOOK_KEY`: existing test webhook shared secret.
- `DANG_N8N_WEBHOOK_URL`: optional HTTPS target, restricted in code to `ata66.app.n8n.cloud` and the exact test or production webhook path. Defaults to the test webhook. The request has a 10-second timeout.

The default `/webhook-test/` URL only works while n8n is actively listening for a test execution in the editor; an inactive workflow does not provide a permanent test endpoint. The `/webhook/` URL is the production endpoint and requires the workflow to be activated. Keep the workflow inactive until the approved end-to-end test window; do not treat a successful Worker deployment as proof that the n8n workflow is reachable.

The Worker does not need a Supabase service-role key. The agent execution route calls Supabase Auth `/auth/v1/user`, then queries `organization_members` using the same user token. RLS restricts the row to the authenticated user; the Worker additionally filters by requested organization and authenticated user ID, requires exactly one active membership, and derives role/department from that row.

The PR branch also contains `POST /v1/gateway/verify`, which checks the canonical HMAC proof with Web Crypto and consumes its JTI through the SQLite-backed `GatewayReplayGuard` Durable Object. The Durable Object currently provides one-time replay rejection keyed by both JTI and request idempotency key; it does **not** cache and replay a prior business response. Do not describe this as full response-level idempotency, and clients must not assume a retry with the same key will return the original result. The inactive n8n Central Agent draft calls this verifier using its existing Header Auth credential reference and applies identity only from the verified response. That credential must send the exact header `x-dang-gateway-key`, with a value equal to the test Worker's `DANG_N8N_WEBHOOK_KEY`; the credential value is intentionally not readable from workflow exports. Verify the header name and test secret match out-of-band before any test deployment. The Worker-to-n8n request uses the same header name and secret.

## Migration status

This is still a test-only partial migration. Conversation routes use the legacy Neon test auth/database path. The new verifier and replay guard exist only in the GitHub PR branch; the live Worker has not been redeployed and its Durable Object namespace has not been provisioned. The inactive n8n workflow has not been published. The two Supabase bindings remain absent on the live Worker. Do not deploy until the credential header name, valid/invalid signature behavior, replay behavior and Supabase token path have passed test-environment E2E.


## Rebuild the PR test Worker source

The captured multipart bundle preserves the live source as observed on 2026-11-28. To assemble a local directory with the captured dependency modules plus the reviewed PR entrypoint and Wrangler config:

```bash
python scripts/assemble_cloudflare_test_worker.py --output ./dang-gateway-test-assembled
```

The script does not deploy anything and never copies a local `.dev.vars` file. Review the output and configure test-only values separately before any approved test deployment.


The Cloudflare-compatible `postgres.js` adapter and all local runtime modules imported by `worker.js` are tracked under `src/`. The historical multipart capture is retained as provenance, not as the deploy source of record. CI checks that every relative Worker runtime import resolves to a tracked file.
