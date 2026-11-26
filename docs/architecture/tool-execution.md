# Tool Execution Architecture

## Ownership

DANG Core owns identity context, tenant authorization, tool selection policy, approval enforcement, idempotency, execution dispatch, and result verification. n8n is an execution and integration runtime; it is not an authorization authority or agent planner.

## Execution Boundary

1. Authenticate the user through the canonical identity provider.
2. Resolve active organization membership and role on the server.
3. Load the tool definition from a tenant-scoped registry.
4. Validate tool version, enabled state, role, permission, and JSON input schema.
5. Bind any approval to the organization, request, requester, approver, tool version, and exact argument fingerprint.
6. Reserve an idempotency key in shared persistent storage.
7. Dispatch a signed request to the configured adapter.
8. Validate the adapter response and persist execution evidence.
9. Return success only when the executor reports success with a result payload.

## Trust Rules

- Model output is an untrusted proposal.
- Client-supplied organization IDs, roles, permissions, and approval claims are never authoritative.
- Tool credentials are never exposed to the model.
- Tool arguments are validated against a strict JSON Schema with additionalProperties disabled.
- High-risk tools must require approval from a different authorized user.
- A changed payload requires a new approval.
- Cross-tenant tool lookup must fail closed.

## Production Requirements

The in-memory registry and idempotency store in this initial implementation are test adapters only. Production requires tenant-scoped Supabase repositories and an atomic shared idempotency reservation. Approval records must be persisted and revalidated at execution time.

The n8n adapter currently defines a standalone HMAC request contract. It is not yet wired to the deployed DANG Gateway. The deployed gateway's authentication contract must be reconciled before any real workflow is called.
