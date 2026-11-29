# DANG test gateway source snapshot

Captured from Cloudflare Workers script content API on 2026-11-28.

## Authoritative source export

- `bundle-2026-11-28.json` is the immutable capture of the original live test Worker source as observed on 2026-11-28 (16 files).
- `worker.js` is the reviewed PR-branch entrypoint. Its code was deployed to the isolated test Worker from source commit `767c748e5d559197ca1da279a4a6e8061a9540ed`; the later `0f92470` commit changed audit documentation only.
- The isolated test Worker accepted version `12` (`aa5ed8c7-9b6f-4ba2-9a2c-76daf3ab69b9`). This is test-only and is not a production deployment.
- `wrangler.toml` declares the SQLite Durable Object class and migration tag. Cloudflare accepted the version and binding configuration, but the platform's applied-migration ledger was not independently exposed; do not claim migration application is separately verified.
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

The Worker does not need a Supabase service-role key. The agent execution route calls Supabase Auth `/auth/v1/user`, then queries `organization_members` using the same user token. RLS restricts the row to the authenticated user; the Worker additionally filters by requested organization and authenticated user ID, requires exactly one active membership, and derives role/department from that row. This path has not yet been proven with a real user's access token and membership.

## Gateway verification and replay behavior

The Worker exposes `POST /v1/gateway/verify`, which checks the canonical HMAC proof with Web Crypto and consumes its JTI through the SQLite-backed `GatewayReplayGuard` Durable Object. The Durable Object provides one-time replay rejection keyed by both JTI and request idempotency key; it does **not** cache and replay a prior business response. Clients must not assume a retry with the same key returns the original result.

Live negative-path evidence on the deployed test Worker:
- n8n execution `#127`: malformed/fabricated claims were rejected with `PROOF_CLAIMS_INVALID`.
- n8n execution `#128`: a structurally consistent proof with a deliberately forged HMAC signature was rejected with `SIGNATURE_INVALID`; the workflow routed to its reject node and reported `businessOperationExecuted:false`.
- The Central Agent workflow remains inactive. These tests do not establish successful authentication or business execution.

The inactive n8n Central Agent draft calls the verifier using its existing Header Auth credential reference and applies identity only from the verified response. That credential must send the exact header `x-dang-gateway-key`, with a value equal to the test Worker's `DANG_N8N_WEBHOOK_KEY`; the credential value is intentionally not readable from workflow exports. The Worker-to-n8n request uses the same header name and secret.

## Migration status and safety boundary

This is a test-only partial migration. Conversation routes still use the legacy Neon test auth/database path. The isolated test Worker has Supabase URL and publishable-key bindings, the test Hyperdrive binding, the replay Durable Object binding, and the two existing secret bindings. No Supabase migration or database write was performed for this deployment. The Durable Object migration's applied state was not separately confirmed.

The n8n Central Agent workflow remains inactive and is configured for the test webhook. No production Worker, production webhook activation, or production database change is authorized by this test deployment. Do not activate n8n or deploy production until valid-user authentication, tenant isolation, replay behavior, credential alignment, and full end-to-end acceptance tests pass.

## CI status

The GitHub Actions run for commit `0f924708130d2d01c682e9245022b84e0219fc2a` failed before exposing any job steps (`steps: null`). A failed-job rerun was requested; the retried job also terminated without step details. The logs endpoint returned no downloadable log object. This is an unresolved runner/job-start failure, not evidence that the test suite passed or that a particular test failed. CI must complete with visible steps and a passing conclusion before the PR can be considered validated.

## Rebuild the PR test Worker source

The captured multipart bundle preserves the original live source as observed on 2026-11-28. To assemble a local directory with the captured dependency modules plus the reviewed PR entrypoint and Wrangler config:

```bash
python scripts/assemble_cloudflare_test_worker.py --output ./dang-gateway-test-assembled
```

The script does not deploy anything and never copies a local `.dev.vars` file. Review the output and configure test-only values separately before any approved test deployment.

The Cloudflare-compatible `postgres.js` adapter and all local runtime modules imported by `worker.js` are tracked under `src/`. The historical multipart capture is retained as provenance, not as the deploy source of record. CI checks that every relative Worker runtime import resolves to a tracked file.



## Live route reconciliation — 2026-11-29

The currently deployed test Worker source was fetched from Cloudflare and compared byte-for-byte with this repository's `worker.js` on the integration branch; the files match exactly (21,440 bytes). Current live bindings include `DANG_SUPABASE_URL` and `DANG_SUPABASE_PUBLISHABLE_KEY`, both configured for the DANG project ref `xxcofgrqofonjqrckkze`, as well as the existing HMAC, n8n, Durable Object, and test Hyperdrive bindings. This supersedes the older binding audit above that said the Supabase bindings were absent.

Important route distinction:
- `POST /v1/agent/execute` uses Supabase Auth and a same-token RLS membership lookup. This is the intended DANG agent route.
- `POST /v1/conversations[/<uuid>/messages]` still uses the hardcoded Neon Auth issuer/JWKS and Neon test database. This is a legacy path and is not approved as the canonical DANG identity/data path. Do not delete it until all callers, especially any mobile client outside this repository, are identified.

The Worker workers.dev subdomain is enabled; custom route metadata is empty. The configured n8n destination remains `/webhook-test/dang-agent-core`. No live code, binding, route, secret, Durable Object, or deployment was changed during this inspection.
