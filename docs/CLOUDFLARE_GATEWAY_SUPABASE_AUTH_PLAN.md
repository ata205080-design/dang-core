# DANG Cloudflare Gateway: Supabase Auth Migration Plan

Status: implementation in PR branch; not deployed. This document records design and release gates. No live Cloudflare settings were changed.

## Current test Worker state

The captured Worker currently:
- validates bearer tokens against a hardcoded Neon Auth issuer and Neon JWKS endpoint;
- accepts an `x-dang-tenant-id` supplied by the caller;
- signs a context that is accepted by a Neon test database function;
- sends agent requests to an n8n `webhook-test` endpoint;
- places `roles: []` and `departmentId: null` in the downstream security context;
- uses a test Hyperdrive binding.

This is not a production trust boundary.

## Target trust flow

1. Receive the bearer access token and tenant ID. Treat both as untrusted input.
2. Validate the access token through the canonical Supabase Auth `/auth/v1/user` endpoint using the configured Supabase URL and publishable/anon key. Use the returned authenticated user ID; never accept a caller-supplied user ID.
3. Query `public.organization_members` through Supabase REST with the same user bearer token and publishable/anon key:
   - select only `role,department_id,status`;
   - filter by the requested organization ID and authenticated user ID;
   - require `status = active`;
   - require exactly one matching membership.
4. Rely on the existing `organization_members_select` RLS policy, which permits a user to read their own membership row and permits authorized organization managers to read organization membership. The Worker must still filter to the authenticated user's own membership and fail closed.
5. Construct the trusted security context from the returned row:
   - `userId`: Supabase Auth user ID;
   - `tenantId`: requested organization ID, accepted only after membership validation;
   - `roles`: one-element array containing the verified membership role;
   - `departmentId`: verified membership department ID.
6. Sign the canonical context with the gateway HMAC key, including issuer, user, tenant, issue/expiry times, nonce and idempotency key.
7. Forward to n8n only through a configured webhook URL. Keep the webhook key in Cloudflare secret storage. Do not expose it to the client.
8. The receiving service must independently validate HMAC, expiry, nonce/idempotency and tenant scope before executing tools.

The same bearer token used for Supabase Auth and RLS-protected membership lookup avoids placing a Supabase service-role key in the Worker.

## Environment bindings

Non-secret configuration:
- `DANG_SUPABASE_URL`
- `DANG_SUPABASE_PUBLISHABLE_KEY` (or the project's anon key, if that is the key type in use)
- `DANG_N8N_WEBHOOK_URL`
- a test/production environment label

Secret bindings:
- `DANG_GATEWAY_HMAC_KEY`
- `DANG_N8N_WEBHOOK_KEY`

Database binding:
- Do not point production traffic at the existing Neon test Hyperdrive.
- If the Worker needs direct database operations, use an explicitly provisioned Supabase-compatible connection and least-privilege database role. Do not use a browser/service-role key as a substitute for tenant authorization.

## Required security tests

- valid token + active membership in requested tenant;
- invalid, expired, revoked and malformed tokens;
- user with no membership;
- user from tenant A requesting tenant B;
- multiple matching membership rows (must fail closed);
- inactive/suspended membership;
- role and department propagation from the database, never from request JSON;
- HMAC tampering, expiry, nonce replay and duplicate idempotency key;
- Supabase Auth/RLS endpoint timeout or 5xx;
- n8n timeout, 4xx and 5xx;
- oversized JSON, malformed JSON and unsupported HTTP methods;
- key rotation and environment separation.

## Release gates

- Replace hardcoded Neon issuer/JWKS logic with Supabase Auth validation.
- Implement and test RLS-protected membership lookup and verified role/department propagation.
- Decide whether the Neon context-acceptance database function is retained only for tests or replaced by a Supabase-side verification mechanism.
- Replace `webhook-test` with a production n8n webhook only after workflow review and explicit release approval.
- Validate idempotency/replay handling and tenant isolation end to end.
- Recreate all secrets out of band.
- Keep the Worker undeployed until all tests pass and production deployment is explicitly approved.

## Important

This plan is based on the captured live `organization_members_select` policy and the current test Worker source. It is not an implementation or a production authorization approval.


## Implementation checkpoint — 2026-11-28

The test Worker source now has a partial Supabase-auth implementation for `POST /v1/agent/execute`:
- Calls `GET {DANG_SUPABASE_URL}/auth/v1/user` with the supplied bearer token and publishable key. The returned user ID is the identity source; JWT claims from the caller are not decoded for this route.
- Queries `/rest/v1/organization_members` using the same bearer token and publishable key, with filters for both requested `organization_id` and authenticated `user_id`, selecting only `role,department_id,status`.
- Requires exactly one row, `status = active`, and one of the database-constrained roles: owner, admin, manager, operator, viewer.
- Derives `roles` and `departmentId` from the returned membership row. No Supabase service-role key is used.
- Signs a short-lived HMAC proof containing user, tenant, role, department, idempotency key, issue/expiry times and nonce. The proof is included in the webhook envelope and signature headers.
- Distinguishes upstream Supabase outages (503) from authentication/membership denials (401/403).

Live schema and RLS were rechecked:
- `organization_members` columns include `organization_id`, `user_id`, `role`, `status`, and nullable `department_id`.
- A unique constraint covers `(organization_id,user_id)`.
- The `organization_members_select` policy permits the user to select their own row or authorized organization management roles to read membership. The Worker additionally scopes to its authenticated user's ID and the requested tenant.

### Remaining gaps — do not treat as production-ready

- Only `/v1/agent/execute` has moved to Supabase Auth. Conversation endpoints still use the legacy Neon JWT/JWKS and Neon test database path.
- The n8n receiver has not yet been updated to independently verify the new HMAC proof, enforce replay/idempotency and validate the tenant/role context. The existing static webhook secret remains in use.
- No live end-to-end request with a real Supabase user token has been run. CI contract tests are not a substitute for that test.
- The new bindings must be set in the test Worker environment out of band before a test request can succeed.
- No Cloudflare Worker deployment, n8n workflow activation, or Supabase production migration was performed.

- Agent execution request bodies are read with a bounded stream reader (24 KB maximum), including chunked requests without a Content-Length header.
- HMAC signing uses an explicit delimiter-separated canonical field sequence to make independent receiver verification deterministic.


## n8n receiver contract checkpoint — 2026-11-28

The inactive `DANG — Central Execution Agent` draft now keeps all identity data untrusted after normalization and calls the Worker verifier before the IF gate. The verifier checks:
- the shared Header Auth sender credential;
- proof key ID and canonical Supabase issuer;
- user, tenant, role, department and idempotency-key consistency;
- the 120-second validity window and JTI format;
- the HMAC-SHA256 signature with Web Crypto;
- one-time JTI consumption through the SQLite Durable Object replay guard.

The `DANG Apply Verified Identity` Code node accepts identity only from a `verified=true` response whose identity claims match the signed proof. Only then can the existing IF gate route to WF-040. The verifier and replay guard are in the PR branch only; they have not been deployed or tested end-to-end.

A manual negative-path execution (execution 103) supplied a forged `VERIFIED_GATEWAY` flag without a proof. It completed successfully with the request status `BLOCKED`, tenant/user context cleared, and no business operation executed. The central workflow remains inactive and unpublished.


## Live test Worker binding audit — 2026-11-28

A read-only Cloudflare settings inspection found only these binding names/types on the deployed test Worker: HMAC secret, n8n webhook secret, and test Hyperdrive. The two new Supabase bindings (`DANG_SUPABASE_URL` and `DANG_SUPABASE_PUBLISHABLE_KEY`) are **not configured yet**. Worker observability settings were also absent.

Therefore the new agent execution route cannot succeed against the live test Worker until those two values are configured out of band. No binding, secret, Worker version, or deployment was changed during this audit. The secret values were not read or displayed.


## Explicit n8n execution gate — 2026-11-28

A security review found that the previous normalization node cleared untrusted identity fields but still connected directly to WF-040. This meant a forged request could reach the orchestrator even though the envelope was marked unverified. That routing flaw is now corrected in the inactive draft:

- `DANG Gateway Verified?` is an explicit IF gate after normalization.
- True branch alone reaches `DANG Execute WF-040 Orchestrator`.
- False branch reaches `DANG Reject Unverified Gateway`, which returns `BLOCKED / GATEWAY_NOT_VERIFIED`, clears tenant/user/role context and sets `businessOperationExecuted=false`.
- Manual execution 105 supplied a forged `VERIFIED_GATEWAY` flag without a proof. It completed successfully through the reject node; the execution trace contains no WF-040 node.
- The draft remains inactive and unpublished. The export snapshot, manifest and pytest contract test were synchronized.

This closes the earlier n8n routing bypass and adds source-level cryptographic verification plus durable JTI replay rejection. These changes remain un-deployed; the live Worker and its bindings are unchanged until the test deployment is explicitly approved.


## Independent HMAC verification and replay protection — 2026-11-28

The PR branch now contains an independent verification path, while the deployed test Worker remains unchanged:

- `POST /v1/gateway/verify` is protected by the existing n8n-to-gateway Header Auth secret (`X-DANG-Gateway-Key`).
- The verifier validates the canonical issuer, key ID, user, tenant, role, department, request ID, expiry and JTI; reconstructs the exact signed payload; and uses Web Crypto `crypto.subtle.verify('HMAC')` with the gateway HMAC key.
- The HMAC also binds a SHA-256 digest of a stable-key-ordered JSON representation of the normalized request, operation, requested workflow IDs, tool list, knowledge flag and payload. The verifier recomputes that digest before accepting identity, preventing the signed identity proof from being detached from or reused with a modified task payload.
- A valid proof is passed to a SQLite-backed Cloudflare Durable Object selected by JTI. `INSERT OR IGNORE` inside `transactionSync` provides one-time consumption; duplicate JTI values are rejected. An alarm removes expired proof state.
- The inactive n8n draft now calls this verifier using its existing Header Auth credential reference. Its identity-application node accepts identity only when the verifier returns `verified=true` and the returned claims match the signed proof. The IF gate still routes failures to BLOCKED and successes to WF-040.
- The Worker source and Wrangler SQLite Durable Object export are versioned on the PR branch. The n8n export and manifests are synchronized.

This is source-level implementation, not a live end-to-end pass. The test Worker has not been redeployed, the Durable Object namespace has not been provisioned, the Supabase bindings remain absent, and the inactive workflow has not been published. A follow-up test must prove the configured Header Auth credential sends the exact `X-DANG-Gateway-Key` header, then exercise valid, invalid-signature, expired and repeated-JTI requests in the test environment.


## Runtime test coverage — 2026-11-28

A Node runtime harness now executes the Worker signing and verification functions directly. It verifies request-digest tampering, invalid HMAC signatures, expired claims, successful one-time proof acceptance and duplicate-JTI rejection. It also executes the `GatewayReplayGuard` class against a transactional SQLite-storage mock to verify insert-once behavior and alarm scheduling. This validates the code paths in isolation; it does not replace a real Cloudflare deployment test of Durable Objects, bindings, credential header matching or the Supabase token path.



## Live test Worker reconciliation — 2026-11-29 (supersedes earlier binding snapshot)

The deployed `dang-gateway-test` Worker source was retrieved read-only and compared byte-for-byte with `deploy/cloudflare/test-gateway/worker.js` on the integration branch: both are 21,440 bytes and match exactly. The live Worker currently has the Supabase URL and publishable-key bindings configured; these match DANG project `xxcofgrqofonjqrckkze`. This supersedes the earlier 2026-11-28 note that those two bindings were absent.

The deployed source contains two distinct identity routes:
- `POST /v1/agent/execute`: Supabase Auth `/auth/v1/user` plus RLS-protected `organization_members` lookup using the same bearer token. Role and department are taken from the membership row, and a short-lived HMAC proof is sent to n8n.
- `POST /v1/conversations[/<uuid>/messages]`: legacy Neon Auth EdDSA/JWKS verification and Neon Hyperdrive database function `dang.accept_gateway_context`.

The first route is aligned to the DANG canonical Supabase project. The second remains a separate legacy Neon-backed path and must not be used as the approved DANG runtime path without an explicit architecture decision. Do not remove it until callers/mobile references are inventoried. The test Worker has its workers.dev subdomain enabled, but no custom routes; the n8n target is still the `webhook-test` URL. The Worker remains test-only and no live configuration or code was changed.

The current Cloudflare test Worker now has the expected Supabase bindings, but this still does not prove a valid real-user request. The remaining release gate is a disposable positive E2E test with a real Supabase test user and active membership, followed by HMAC/JTI/replay validation and n8n test-webhook response validation.
