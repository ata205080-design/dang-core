# Phase 173 — Identity, Tenant, and Authorization Boundary Audit

Date: 2026-12-08
Branch: `feat/dang-durable-runtime-wiring`
Pull request: #33 (Draft; not merged)

## Scope

Source review of the existing FastAPI identity paths and their Supabase authorization contracts across Agent, Operations, Knowledge, Approval, Billing, and Privacy. This phase is an audit, not a replacement of existing security controls.

## Findings by domain

### Shared identity provider

`dang.integrations.supabase_identity.SupabaseIdentityProvider.authenticate` first validates the supplied Supabase access token through the Auth user endpoint, then queries membership using both the requested organization ID and the authenticated user ID. The result is rejected when the membership row does not match those identifiers, is inactive, or has an unsupported role. The verified user, organization, and role are returned as the trusted identity object.

### Agent and Operations

- Agent and operation acceptance build `TrustedExecutionContext` from the verified identity, not from request-body role or permission fields.
- Agent Core derives tool permissions from the verified role and tool allowlist; the request body cannot inject trusted permissions.
- Operation status forwards the bearer token to the tenant-scoped ledger lookup after identity verification.
- Unknown-outcome resolution checks the verified role against owner/admin/manager and records the verified user ID as resolver.
- The hidden operation worker route is not part of OpenAPI, uses a configured credential of at least 32 characters, compares it with `compare_digest`, and fails closed when the worker or key is unavailable.

### Knowledge

- User requests carry the user's bearer token to storage and repository/RPC operations.
- The reviewed SQL RPC contracts require an authenticated `auth.uid()`, validate organization membership/role, and constrain document ownership for ingestion and chunk replacement.
- Knowledge search checks active organization membership and binds document/chunk selection to the requested organization.
- Private Storage policies separate member reads from operator-level insert/update/delete and validate the organization component of the object path.
- API-level document status and queue operations preserve organization and document identifiers and rely on the corresponding user-scoped database/storage enforcement.

### Approval

- Approval inbox and decision calls forward the user's bearer token to the existing persistence layer.
- The SQL decision function derives the actor from `auth.uid()`, checks the organization manager role, rejects self-approval, and only accepts pending, unexpired requests.
- The inbox query excludes the requester's own approvals and limits results to authorized organization managers.
- Private approval execution payloads have RLS enabled and are not directly granted to anon/authenticated; access is mediated by restricted functions.

### Billing

- Organization-scoped subscription, purchase, usage, and ledger paths authenticate the bearer token against the requested organization.
- Usage metering's SQL function independently checks `auth.uid()` and active organization membership, validates positive finite quantity and idempotency, and writes the usage and ledger records transactionally.
- Billing tables enable RLS; organization data policies use membership checks, while the active plan catalog is readable to authenticated users.
- Google Play purchase activation additionally checks owner/admin role. Pub/Sub RTDN uses its separate OIDC audience/service-account verification path.

### Privacy / account deletion

- Account deletion is user-scoped rather than organization-scoped: the API authenticates the user token and the SQL functions derive the subject from `auth.uid()`.
- RLS limits request reads/inserts to the current user; authenticated users cannot directly update or delete request rows.
- The request/status RPCs are granted to authenticated users and do not accept a caller-selected user ID.

## Audit conclusion

No confirmed cross-tenant authorization bypass was identified in the reviewed paths and SQL contracts. The existing design consistently uses verified user tokens, authenticated identity, organization membership, role gates, RLS, and narrowly granted RPCs.

This is not a blanket security certification. It does not prove every policy, trigger, migration history, provider integration, or production database state is correct. In particular, the production database has not been mutated or independently introspected in this phase.

## Evidence reviewed

- `apps/api/src/dang/integrations/supabase_identity.py`
- `apps/api/src/dang/api/v1/agent.py`
- `apps/api/src/dang/api/v1/operations.py`
- `apps/api/src/dang/knowledge/api.py`
- `apps/api/src/dang/tools/approval_api.py`
- `apps/api/src/dang/billing/api.py`
- `apps/api/src/dang/privacy/api.py`
- `supabase/migrations/20261126180000_dang_tool_execution_persistence.sql`
- `supabase/migrations/20261126183000_dang_approval_request_creation.sql`
- `supabase/migrations/20261126190000_dang_approval_decisions.sql`
- `supabase/migrations/20261126200000_dang_approval_inbox.sql`
- `supabase/migrations/20261126210000_dang_private_approval_execution_payloads.sql`
- `supabase/migrations/20261126265000_dang_knowledge_rpc_contracts.sql`
- `supabase/migrations/20261126267000_dang_private_knowledge_storage.sql`
- `supabase/migrations/20261127090000_dang_billing_foundation.sql`
- `supabase/migrations/20261127093000_dang_billing_usage_metering.sql`
- `supabase/migrations/20261127170000_dang_account_deletion_requests.sql`

Existing regression suites include `tests/test_supabase_identity.py`, `tests/test_agent_api.py`, `tests/test_operation_accept_endpoint.py`, `tests/test_operation_resolution_endpoint.py`, `tests/test_knowledge_api.py`, `tests/test_approval_api.py`, `tests/test_billing_api.py`, `tests/test_billing_history_api.py`, and `tests/test_account_deletion_api.py`. The CI workflow also applies and exercises the relevant SQL migrations in a disposable PostgreSQL environment.

## Remaining verification work

1. Compare every production-relevant RLS policy and RPC grant against the complete migration chain, not just the selected source files.
2. Verify role/permission behavior against a matrix of owner, admin, manager, operator, and viewer across all routers.
3. Audit worker/service-role paths separately from user-token request paths.
4. Review GuardrailEngine, Agent Core planning, tool dispatch, and the dedicated security classifier end-to-end.
5. Keep production database inspection read-only unless the user explicitly approves a separate operation.

## Safety

No production Supabase query that mutates data, no live migration, no secret change, no worker activation, no deployment, and no merge was performed.
