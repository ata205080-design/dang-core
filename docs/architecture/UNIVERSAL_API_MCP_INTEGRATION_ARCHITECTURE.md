# DANG — Universal API and MCP Integration Architecture
Status: Architecture decision for the integration platform
Date: 2026-11-29

## Decision
DANG must be connector-agnostic and extensible. It must accept external integrations through two first-class protocols:
1. **API integrations** — outbound calls to external REST/HTTP APIs and inbound authenticated webhooks/callbacks.
2. **MCP integrations** — connections to remote Model Context Protocol servers and their declared tools/resources/prompts, subject to DANG governance.

Slack, Telegram, Instagram and any other service are examples of connectors, not a closed or hardcoded list. Do not design one bespoke code path per vendor when a generic adapter and manifest can express the integration. Vendor-specific adapters are permitted only where authentication, protocol or event semantics require them.

## Responsibility boundaries
- **Mobile app:** the only DANG client UI. Users/admins configure integrations, view connection status, choose permitted capabilities and approve sensitive actions. Never store provider secrets in the mobile client.
- **FastAPI Integration Control Plane:** owns connector catalog, connection instances, credential references, OAuth/API-key lifecycle, scopes, health state, webhook registrations, quotas, audit and tenant binding.
- **Agent Core:** remains the planner/decision engine. It does not directly receive arbitrary connector credentials or execute unregistered tools.
- **Integration Gateway / Tool Runtime:** normalizes API and MCP operations into one governed tool contract and executes them through the existing ToolDispatcher/GuardrailEngine.
- **Supabase:** source of truth for tenant-owned integration definitions, connection metadata, grants, tool manifests, audit references and billing/metering references. Secrets must be stored only in an approved secret manager or encrypted server-side vault; never plaintext in ordinary rows, Git, logs or mobile storage.
- **Cloudflare Gateway:** public inbound edge for authenticated webhooks/callbacks and approved client ingress. Validate signatures, timestamps, replay/idempotency and tenant binding before forwarding.
- **n8n:** optional workflow orchestrator and event automation adapter. It is not the connector registry, not the Agent Core and not the trust authority. Existing n8n modules remain intact.
- **MCP:** protocol adapter, not an authorization bypass. Tool calls must be filtered and governed by the same tenant, actor, role, schema, risk, approval, budget, timeout, idempotency and audit controls as API tools.

## Unified connector contract
Every connector is represented by a versioned manifest:
- connector_id, display_name, protocol (api|mcp), version;
- provider identifier and optional base URL / MCP transport;
- authentication type (OAuth2, API key, service credential, signed webhook, none only for public read-only APIs);
- requested scopes and granted scopes;
- tenant/organization binding and connection owner;
- capabilities and operation manifests;
- input/output JSON Schemas with closed object schemas;
- operation risk classification (read, write, destructive, financial, external-message);
- approval requirement and allowed actor roles;
- timeout, retry policy, rate limit, idempotency mode and cost/metering category;
- webhook/event subscription declarations and signature verification requirements;
- health/last-verified state and audit metadata.

Connection instances are tenant-scoped and separate from connector definitions. A connector definition never contains a tenant's secret. One connector can have many independent connection instances across organizations, and one organization can connect multiple providers.

## Execution pipeline
1. Authenticate the DANG user/service and resolve active organization membership.
2. Resolve a tenant-owned connection instance and verify that it is enabled and healthy.
3. Resolve the requested operation from the connector manifest; reject unknown or disabled operations.
4. Intersect provider scopes with DANG organization grants, actor roles and operation policy.
5. Validate input against the operation's strict JSON Schema and apply output size/type limits.
6. Classify risk; require human approval for sensitive writes, destructive changes, financial operations and external messages according to policy.
7. Apply per-tenant, per-actor and per-connection quotas, rate limits, budget limits and timeout.
8. Reserve durable idempotency and append the operation/audit record before dispatch.
9. Execute via API adapter, MCP client or n8n workflow adapter using a short-lived server-side credential reference.
10. Validate and normalize the result; redact secrets/PII where required; persist outcome and usage/cost.
11. Return a structured observation to Agent Core. Never let provider output alter policies, scopes or tool registration.

## API connection modes
- **Outbound API:** generic HTTP client with allowlisted HTTPS destinations, DNS/IP protections, redirect restrictions, bounded timeouts, response size caps, strict content types, secret redaction, SSRF protections and per-connection auth injection.
- **Inbound webhooks:** Cloudflare verifies provider signature/OAuth state, timestamp, replay window and idempotency before routing to FastAPI. Webhook payload is untrusted data and cannot directly invoke a privileged tool.
- **OAuth2:** authorization-code + PKCE where supported, state/nonce validation, exact redirect URI allowlist, minimal scopes, encrypted refresh tokens, rotation/revocation and disconnect lifecycle.
- **API keys/service credentials:** server-side secret vault only; redact on every log/error path. Support rotation and revocation without changing connector definitions.

## MCP connection modes
- Support remote MCP servers through explicitly approved transports supported by the implementation (start with Streamable HTTP; add stdio only for controlled server-side deployments).
- Treat server discovery/list-tools output as untrusted metadata. Require admin review/allowlisting before an MCP tool becomes available to Agent Core.
- Pin server identity/endpoint, protocol compatibility and manifest version. Verify TLS; block private/link-local/metadata IP destinations unless explicitly allowed for controlled self-hosted deployments.
- Do not automatically execute every discovered tool. Admin selects tools, scopes, roles and risk policy per organization.
- Enforce per-call timeouts, cancellation, bounded results, rate/budget limits, idempotency where supported and audit.
- MCP resources/prompts are data/context inputs, not authority to change DANG policies or reveal another tenant's data.
- Support server health checks and revocation. A compromised MCP server must be disconnectable immediately.

## Security and tenant isolation
- Default deny; least privilege; tenant isolation is enforced server-side.
- No client-supplied organization, actor, role, scope, verified flag or registry resolution is trusted.
- Connector tools use the existing trusted execution context and dispatcher. Do not create a second bypass execution path.
- Never pass service-role/database master credentials to an MCP server or provider.
- Secrets are referenced, not copied into prompts, model context, n8n payloads or audit logs.
- Prompt injection in API responses, MCP tool descriptions, resources or webhook payloads is untrusted content. Guardrails must separate data from instructions.
- Read operations may be auto-approved only when explicitly policy-enabled. Writes, deletes, money movement, permissions changes and external communications require approval policy.
- Maintain immutable audit evidence for connection changes, grants, tool calls, approvals, failures, retries and revocations.

## Storage model (logical; not a migration)
Proposed logical entities to reconcile against existing tables before any schema change:
- connector_catalog — provider/protocol definitions and versioned manifests;
- organization_connections — tenant-owned connection instances and status;
- connection_secret_refs — vault references and rotation metadata only;
- connection_grants — approved scopes, actors/roles and enabled capabilities;
- connector_operations — normalized operation manifests and policy;
- connector_webhook_subscriptions — event registration and verification metadata;
- connector_audit_events — append-only lifecycle and execution evidence;
- connector_usage — metering and billing references.

Do not create these tables until the existing schema, migrations and billing/ledger model have been reconciled. Reuse existing registries and persistence where they fit; avoid duplicate connector catalogs, secrets stores or execution ledgers.

## Mobile UX
Keep the existing DANG mobile app as the only client. Add an Integrations area with:
- API Connections;
- MCP Servers;
- Connected Services;
- Available Tools and Permissions;
- Activity / Usage / Errors.

Users can add a generic API connection or MCP server, configure credentials securely, inspect discovered capabilities, explicitly enable selected tools, and revoke access. Vendor templates can accelerate setup but must not constrain the catalog to a fixed vendor list. No separate web console or developer portal is introduced.

## Phased implementation order
0. Preserve and finish existing Agent Core, Supabase registry, execution persistence, Guardrail and n8n contract gates.
1. Design and test the unified connector manifest and normalize it to the existing ToolDefinition/ToolDispatcher contract.
2. Implement generic outbound API adapter with SSRF and secret controls; add inbound webhook verification through Cloudflare.
3. Implement tenant connection and grant lifecycle, credential-vault references, audit and quotas after schema reconciliation.
4. Implement governed MCP client/registry using the same execution boundary.
5. Add optional n8n adapter integration without bypassing the unified policy layer.
6. Add vendor templates (Slack, Telegram, Instagram and others) as configuration/adapter packages, not hardcoded core dependencies.
7. Add mobile integration configuration and approval/usage screens.
8. Add connector contract tests, tenant-isolation tests, abuse tests and disposable-environment E2E before release.

## Explicit non-goals
- No voice, STT, TTS or telephony.
- No separate web app, web admin panel or developer portal.
- No direct model-to-provider execution or model access to raw credentials.
- No auto-enabling discovered MCP tools.
- No automatic schema migration, production connector activation, OAuth authorization or n8n workflow activation.
