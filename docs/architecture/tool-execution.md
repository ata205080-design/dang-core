# Python-native Tool Execution Architecture

## Ownership

DANG Core owns authentication context, tenant authorization, tool selection policy, approval enforcement, idempotency, execution dispatch, result verification, audit evidence, and recovery. All orchestration and business workflow execution is implemented in repository-owned Python code.

## Execution boundary

1. Authenticate the user through the canonical identity provider.
2. Resolve active organization membership and role on the server.
3. Load the tool definition from the tenant-scoped registry.
4. Validate tool version, enabled state, role, permission, and strict JSON input schema.
5. Bind approvals to organization, request, requester, approver, tool version, and the exact argument fingerprint.
6. Reserve the idempotency key in shared persistent storage.
7. Dispatch to exactly one selected adapter: an explicitly registered local Python callable, an allowlisted HTTP API client, or an allowlisted MCP client.
8. Validate the result and persist execution evidence.
9. Report success only when the executor returns a validated successful result.

## Trust rules

- Model output is an untrusted proposal, never an authorization decision.
- Client-supplied organization IDs, roles, permissions, and approval claims are not authoritative.
- Tool credentials are never exposed to the model.
- Tool arguments are validated against closed JSON Schemas.
- High-risk operations require approval from a different authorized user.
- A changed execution snapshot requires a new approval.
- Cross-tenant tool and target lookup fails closed.
- A missing adapter or target never falls back to another provider.
- Ambiguous outcomes after a possible side effect are quarantined for reconciliation, not blindly retried.

## Runtime and persistence

FastAPI handles asynchronous API and webhook ingress. HTTPX clients handle bounded outbound API/MCP requests. Celery workers and Redis broker background execution; PostgreSQL/Supabase remains the durable source of truth for operation state, leases, idempotency, audit records, and recovery.

In-memory registries and idempotency stores are test adapters only. Production requires tenant-scoped persistent records and atomic idempotency reservation.
