# Phase 94 — Authenticated Tenant Context Fencing

Date: 2026-11-29

## Finding

The production `SupabaseIdentityProvider.authenticate` implementation already verifies the active membership against the requested organization using the user's bearer token and validates the returned organization/user/status/role fields.

However, the API route trusted the returned `AuthenticatedOrganizationUser` object without independently asserting that its `organization_id` matched the organization requested in the body. The production provider currently guarantees this equality, but an alternate provider implementation, test double, or future provider regression could violate the contract and cause the route to continue under a different tenant context.

## Change

Added a fail-closed equality check immediately after identity resolution in both:
- `POST /v1/agent/run`
- `POST /v1/approvals/{approval_id}/continue`

If the verified identity's organization differs from the requested organization, the route returns HTTP 403 before conversation access, Agent Core invocation, or approval continuation.

Added `test_agent_endpoint_rejects_identity_provider_organization_mismatch`, which asserts HTTP 403 and confirms Agent Core is never invoked.

## Safety

- This is defense-in-depth; it does not replace Supabase membership verification.
- Existing RLS, role allowlists, Guardrails, approval validation, tool dispatch, billing, and persistence are unchanged.
- No new client-supplied identity or permission fields were introduced.
- No database or migration change was made.

## Verification

- Updated `apps/api/src/dang/app.py` and fetched it back successfully.
- Updated `tests/test_agent_api.py` and fetched it back successfully.
- Commits: `b49e08cd82f662158d6d39fc44909b804469be40` and `e8e63d5074eabf6bb77492c31a58c9deff8617c4`.
- CI workflows triggered but completed with failed conclusions and returned `steps=null`, `logs_url=null`; log download returned `BlobNotFound`. Therefore the new test has not been executed or verified as passing.

No Supabase/Neon data, Storage, n8n workflow, Cloudflare setting, payment setting, secret, production deployment, pull request merge, or default branch was changed.
