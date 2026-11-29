# Phase 42 — Versioned Connector Manifest Foundation
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Objective
Add an additive, fail-closed contract for future organization-scoped API, MCP, and existing n8n connector registrations without replacing the current tool registry, n8n adapter, Supabase, Cloudflare Gateway, or secret configuration.

## Implemented
- Added `apps/api/src/dang/tools/connector_contracts.py`.
- Added `tests/test_connector_contracts.py`.
- Connector providers are explicitly enumerated: Slack, Telegram, Instagram, and Custom.
- Connector protocol is explicit: API, MCP, or n8n.
- Transport is protocol-bound: HTTPS, MCP Streamable HTTP, or the existing n8n webhook adapter.
- Each manifest is versioned and carries an organization UUID, user/organization scope, explicit granted scopes, bounded timeout, and approval requirement.
- Credentials are represented only by opaque `secret://` references; raw tokens/passwords are not accepted as fields.
- API/MCP endpoint hosts must be explicitly allowlisted. Endpoint URLs must use HTTPS, have no embedded userinfo/query/fragment, use only default/443 port, and match an exact allowlisted public DNS hostname.
- IP-literal, localhost, local/internal/test hostnames are rejected in the allowlist.
- API method allowlist is restricted to GET/POST/PUT/PATCH/DELETE.
- MCP requires explicit server and tool names and Streamable HTTP transport.
- n8n manifests reference a workflow ID only; webhook authority remains in the existing server-side N8nAdapter configuration.
- Custom connectors cannot be enabled until separately reviewed.
- StrictModel rejects unknown fields, preventing callers from smuggling raw access tokens into the manifest.

## Validation performed
The focused test module was executed in an isolated local validation harness using Pydantic 2.13.5 and pytest 9.0.2:
- 18 tests passed.
- Covered valid Slack API, Telegram MCP, and Instagram/n8n metadata contracts.
- Covered HTTP downgrade, URL userinfo, nonstandard port, query-string secret, host mismatch, loopback/IP literals, metadata IP, internal DNS, raw secret, TRACE method, timeout bounds, protocol target confusion, custom enablement, unknown fields, and normalization.

This is focused contract validation only. It is not a full repository test suite, live connector test, OAuth test, MCP handshake, n8n execution, or production deployment.

## Safety and integration boundary
- No existing database schema or migration changed.
- No Supabase registry records were inserted or updated.
- No n8n workflow was changed, activated, or executed.
- No Slack, Telegram, or Instagram credentials were created or connected.
- No Cloudflare Worker, Gateway route, or secret was changed.
- No connector runtime or outbound network client was added. This is intentionally a metadata/validation foundation, not an active integration.

## Remaining before runtime activation
1. Reconcile canonical registry schema and add a versioned connector registry using an approved forward-only migration only after baseline provenance is recovered.
2. Implement secret-reference resolution through the existing approved secret manager; never read secrets from connector payloads or model output.
3. Implement OAuth lifecycle and provider-specific scope verification for Slack, Telegram, and Instagram.
4. Implement API and MCP adapters behind the existing GuardrailEngine/ToolDispatcher boundary.
5. Enforce tenant/user connection ownership, per-connection grants, revocation, rotation, and audit events.
6. Enforce DNS/IP resolution checks at connection time and on redirects/re-resolution to close DNS rebinding/SSRF paths; keep redirects disabled by default.
7. Bind approval, idempotency, durable Agent Run, usage metering, and connector execution receipt to the same immutable execution identity.
8. Add disposable integration tests for cross-tenant isolation, scope downgrade, token revocation, timeout, retries, replay, approval, and external side-effect verification.
9. Only then consider enabling a connector, with explicit user approval.

## Result
A reusable, strict, provider-neutral connector manifest contract is now present and its focused tests pass. Existing integrations remain untouched and inactive. This establishes the contract boundary for the next implementation stage without bypassing current security or financial controls.
