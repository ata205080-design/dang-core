# Phase 102 — API/MCP Execution Boundary and Implementation Plan

Date: 2026-11-29

## Objective

Continue the API/MCP connector work without replacing the existing n8n path, duplicating the dispatcher, changing production infrastructure, or inventing missing database schema.

## Source evidence reviewed

- `apps/api/src/dang/tools/connector_contracts.py`
- `apps/api/src/dang/tools/dispatcher.py`
- `apps/api/src/dang/tools/registry.py`
- `apps/api/src/dang/tools/supabase_registry.py`
- `apps/api/src/dang/tools/adapters/n8n.py`
- `apps/api/src/dang/guardrails/engine.py`
- `pyproject.toml`
- Phase 92 connector runtime readiness audit.

## Confirmed existing foundation

1. `ConnectorManifest` already defines versioned API, MCP Streamable HTTP and n8n connector metadata. It is explicitly metadata-only; it does not create clients or execute operations.
2. API manifests require HTTPS, an explicit hostname allowlist, an HTTP method and a server-side `secret://` reference. MCP manifests require Streamable HTTP, an endpoint, server/tool names and an allowlist.
3. Manifest validation rejects URL credentials, query strings, fragments, non-443 ports, IP literals in host allowlists, and custom connectors marked enabled.
4. `ToolDispatcher` already centralizes tenant-scoped tool lookup, role authorization, input-schema validation, approval, idempotency, timeout handling, uncertain external outcomes, output-schema validation and persistence.
5. The production Supabase registry currently resolves `tool_registry` and `workflow_registry` records into n8n workflow-backed `ToolDefinition` objects. It is not yet a general API/MCP connection registry.
6. The existing n8n adapter is a concrete HTTP executor. It disables redirects and treats ambiguous POST/response failures as uncertain external outcomes.
7. Guardrails reload the current tenant-scoped tool definition and reject any definition drift after planning.

## Runtime gaps (do not mark complete)

- No API HTTP operation adapter was found in the reviewed tools adapter package.
- No MCP client / Streamable HTTP protocol adapter was found.
- No tenant-owned API/MCP connection-instance lifecycle was found in the reviewed registry path.
- No OAuth grant lifecycle or secret-vault resolver implementation was found in the reviewed path; `secret://` is currently a validated reference string, not proof of secret resolution.
- MCP discovery results are not wired into the production registry with an admin approval/allowlist lifecycle.
- The API/MCP adapters are not yet proven to be routed through the existing dispatcher.

## Required target design

### A. Preserve one execution pipeline

Keep the existing `ToolDispatcher` as the only side-effect execution boundary. Add a provider-neutral executor router behind its existing `ToolExecutor` interface; do not create a second dispatcher or bypass Guardrails, approval, idempotency, timeout, output validation, and audit.

The router must resolve the connector from trusted, tenant-scoped registry data. It must never accept an endpoint, secret, organization ID, role, or permission supplied by the model as authoritative.

### B. Secret resolution

Introduce an injectable server-side `SecretResolver` interface that accepts a tenant-bound secret reference and returns a short-lived credential only to the selected adapter. The interface must support ownership checks, revocation/rotation, provider-specific OAuth token refresh, redaction, and fail-closed behavior. Credentials must never be stored in ordinary tool config JSON, returned to the model, or written to logs.

Do not choose or wire a concrete vault until the already-configured Cloudflare/Neon/Supabase secret capabilities and deployment boundary are verified.

### C. API transport

Implement REST first, behind the existing dispatcher:
- allowlisted HTTPS host and approved method/path/operation;
- DNS resolution and private/reserved IP rejection at connection time;
- DNS rebinding protection and redirect prohibition (or full revalidation if redirects are later explicitly supported);
- strict request/response content types and bounded request/response bytes;
- connect/read/total timeout and cancellation;
- credential injection only after endpoint validation;
- output schema validation by the existing dispatcher;
- no automatic retry for side-effecting calls unless the remote service provides a proven idempotency contract.

GraphQL can follow as a separately allowlisted operation mode after REST passes the same security gates.

### D. MCP transport

Implement MCP Streamable HTTP as a distinct protocol adapter behind the same executor router:
- pin the server endpoint and identity to a tenant-approved connection;
- treat initialize/capability/tool discovery responses and tool descriptions as untrusted input;
- require an administrator to approve each exposed tool and its input/output schema before registry publication;
- enforce per-tenant and per-user scopes, quotas, timeout, output bounds and audit;
- never dynamically execute newly discovered tools without an approval/version change;
- prevent server-provided URLs or redirects from escaping the approved endpoint boundary.

### E. Persistence and billing integration

Before changing schema, recover the seven exact missing canonical baseline migration sources and map the existing live tables for connector connections, secret references, approvals, audit, usage and billing. Reuse existing financial ledgers and entitlement/metering services; do not create duplicate tables or counters.

## Implementation order and gates

1. Recover exact canonical baseline migrations and reconcile against the existing database. No synthetic migrations and no production migration repair.
2. Read-only map existing connection, secret, tool registry, approval, audit, usage and billing contracts.
3. Implement and test the secret resolver abstraction with a fake test vault; no production secret is read.
4. Implement REST adapter with SSRF/DNS/redirect/body-size/timeout/cancellation tests.
5. Route REST adapter through the existing dispatcher and prove approval/idempotency/output-validation behavior remains intact.
6. Add tenant connection lifecycle using only verified existing persistence contracts or a separately approved migration.
7. Implement MCP Streamable HTTP adapter and explicit tool discovery approval.
8. Add connector-level metering using the existing billing/financial ledger.
9. Keep API/MCP execution disabled until all security tests and CI gates pass.

## Verification and change boundary

This phase is a source review and implementation plan only. No application code, dependency, database schema/data, Storage policy, n8n workflow, Cloudflare configuration, payment setting, secret, production deployment, PR merge, or default branch was changed. No runtime tests were run or claimed.

The seven canonical baseline migrations are still an independent blocker. Do not treat the disposable generated candidate SQL as historical source or apply it to production.
