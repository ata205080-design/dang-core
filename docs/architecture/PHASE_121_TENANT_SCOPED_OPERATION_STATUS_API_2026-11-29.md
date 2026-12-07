# Phase 121 — Tenant-Scoped Operation Status API

Date: 2026-11-29
Branch: `feature/operation-ledger-outbox`
Status: Source implementation committed; tests not executed; migration not applied

## Security design

The operation and outbox tables have RLS enabled and direct table privileges revoked from application roles. The mobile client must not query either table directly.

A dedicated `get_agent_operation_status(organization_id, operation_id)` RPC was added as a security-definer read boundary:

- Requires a non-null authenticated Supabase user.
- Requires a current active membership in the requested organization.
- Allows the operation actor to read their own operation.
- Allows organization owner, admin, and manager roles to read operations within that organization.
- Returns only operation ID, request ID, status, result, error code, and lifecycle timestamps.
- Does not return operation payload, actor identity, lease token, lease generation, worker identity, or outbox metadata.
- Returns null for operations outside the caller's permitted scope.

The function uses an empty search path and fully qualified relation/function names. Execution is revoked from PUBLIC and anon, and granted to authenticated.

## API implementation

- Added `SupabaseOperationLedger.get_status`, which calls the RPC with the caller's user access token rather than the service-role credential.
- Added authenticated `GET /v1/operations/{operation_id}?organization_id=...`.
- The route first verifies the access token and active membership, then calls the tenant-scoped RPC.
- Missing or out-of-scope operations return 404; invalid credentials return 401; inactive membership returns 403; upstream failures return 502.
- The API validates the RPC response shape and rejects unexpected internal fields.

## Regression tests added

- Status RPC uses the user bearer token.
- Safe status fields are returned while payload and lease fields are absent.
- Missing/out-of-scope status returns null.
- Unexpected internal fields are rejected.
- API route requires bearer authentication and forwards the authenticated token and tenant scope.

## Safety and verification

- Migration file is source-only and has not been applied to Supabase.
- No production data, schema, RLS policy, or credentials were changed.
- No external integration provider workflow or worker schedule was activated.
- Worker remains disabled by default and has no automatic scheduler.
- No merge or deployment was performed.
- Tests have not been executed; no test pass is claimed.
- Canonical historical migration-source recovery remains a prerequisite before any database migration is applied.

## Next phase

Define durable run and step continuation for multi-step AgentCore plans, using verified existing schema and without inferring missing canonical migrations. The current async acceptance path remains limited to one independent tool step.
