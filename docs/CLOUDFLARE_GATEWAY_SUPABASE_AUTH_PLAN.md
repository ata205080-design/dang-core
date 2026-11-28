# DANG Cloudflare Gateway: Supabase Auth Migration Plan

Status: design/review artifact only. No Worker source or Cloudflare settings were changed by this document.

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
