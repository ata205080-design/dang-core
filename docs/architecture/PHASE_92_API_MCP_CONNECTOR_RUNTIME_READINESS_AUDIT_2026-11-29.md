# Phase 92 — API/MCP Connector Runtime Readiness Audit

Date: 2026-11-29

## Scope

Read-only review of the existing connector manifest, Supabase tool registry, dispatcher, and integration architecture. The purpose is to distinguish implemented execution paths from metadata-only foundations and to preserve the existing n8n/Guardrail/approval/idempotency pipeline.

## Confirmed implementation

- `ConnectorManifest` is a strict, versioned metadata contract for API, MCP Streamable HTTP, and n8n webhook connector declarations.
- The manifest binds a connector to an organization, requires a server-side `secret://` reference, restricts HTTPS endpoints to explicit host allowlists, rejects URL credentials/query/fragment and non-443 ports, and enforces protocol/transport target consistency.
- Custom connectors cannot be enabled through this contract.
- The existing Supabase tool registry loads tenant-scoped `tool_registry` and `workflow_registry` entries, requires enabled records, intersects tool/workflow roles, and rejects a workflow whose risk classification is lower than its tool.
- Existing governed execution is through `ToolDispatcher` and the n8n adapter, with the established approval, idempotency, timeout, output validation, and recovery controls.
- The architecture document explicitly requires API/MCP operations to use the same dispatcher and controls, not a bypass execution path.

## Gap confirmed

- The connector manifest docstring and code are metadata-only: no API HTTP executor or MCP client is constructed from a manifest.
- The production registry inspected here is the existing tool/workflow registry; no implemented tenant-owned API/MCP connection-instance lifecycle, OAuth grant lifecycle, secret-vault resolution, MCP discovery approval, or API/MCP operation execution adapter was found in the inspected tools package.
- Therefore API and MCP are represented in the contract and architecture, but must not be described as fully connected or executable. n8n remains the implemented workflow execution adapter.
- No API/MCP manifest is wired into Agent Core tool discovery/dispatch in the reviewed path.

## Safe decision

Do not enable API/MCP runtime, add a second dispatcher, store provider credentials in ordinary Supabase rows, or activate discovered tools. Before implementation:
1. Recover and reconcile the canonical baseline migrations (seven source migrations remain missing).
2. Map existing connection, secret-reference, approval, audit, usage and billing tables to the architecture; do not create duplicate registries or ledgers.
3. Define a secret-manager interface using references only, including rotation/revocation and tenant ownership.
4. Implement one outbound transport at a time behind the existing dispatcher, with DNS/IP and redirect revalidation, bounded body/response sizes, strict content types, timeout/cancellation, redaction and durable audit.
5. For MCP, treat discovery output as untrusted; require explicit admin allowlisting per tool, scope/role/risk checks and protocol/endpoint pinning before exposure to Agent Core.
6. Add isolated tests for cross-tenant access, SSRF/DNS rebinding, redirect escape, secret leakage, approval bypass, output-schema violations, cancellation, quotas and idempotent retries.
7. Keep all connector execution disabled until tests and the deployment gate pass.

## Verification

- Source files were reviewed on branch `integration/dang-backend-safe-consolidation-2026-11-29`.
- No application code, database schema, secret, n8n workflow, Cloudflare config, billing setting or production deployment was changed in this audit.
- This is a source audit, not a runtime test or production verification. No test result is claimed.
