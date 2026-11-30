# ADR — Provider-Neutral Tool Registry with Legacy n8n Compatibility

Date: 2026-11-30
Status: Accepted; registry compatibility implemented in Phase 133 and target-reference contract partially implemented in Phase 134
Branch: `feature/operation-ledger-outbox`

## Context

The execution contracts and router recognize `local`, `api`, `mcp`, and `n8n`. The current Supabase registry remains n8n-coupled: it requires `config.workflow_key`, loads the matching `workflow_registry` row, and requires `n8n_workflow_id`.

The existing n8n implementation and exported workflow inventory are valuable production assets. They must remain compatible during provider expansion.

## Decision

Use an additive, per-tool provider target in the existing JSON `tool_registry.config` object. Preserve the current n8n resolution path as the legacy default. Phase 133 implements provider-conditional registry lookup; Phase 134 adds typed target references and versioned payload compatibility. API/MCP adapters and runtime target catalogs remain future work.

### Compatibility rules

1. If `config.execution_provider` is absent, interpret the tool as legacy `n8n`.
2. If the provider is `n8n`, preserve the current `workflow_key` → tenant-scoped `workflow_registry` → `n8n_workflow_id` resolution and all current role/risk checks.
3. For `local`, resolve only a server-side allowlisted local tool identifier. Never dynamically import or evaluate a name from tenant configuration.
4. For `api`, resolve a server-side endpoint reference (not a raw URL supplied by a tenant or model). Endpoint policy must enforce HTTPS, destination allowlists, bounded timeouts/body sizes, no redirects by default, and server-side secret references.
5. For `mcp`, resolve a server-side MCP server/connection reference and a tool identifier through an explicit allowlist. Tenant configuration must not supply arbitrary credentials or unrestricted network destinations.
6. All providers continue to use the same tenant-scoped tool authorization, role checks, risk checks, approval validation, input/output JSON Schema validation, audit context, and idempotency boundary.
7. No implicit provider fallback is permitted. If the selected target is missing or unavailable, fail closed.
8. The provider target is included in the execution snapshot/fingerprint. A target change between acceptance and execution must be rejected as a changed execution target.

## Proposed configuration envelope

Legacy n8n remains valid without a provider key:

```json
{
  "workflow_key": "inventory.read",
  "version": "1.2.0",
  "input_schema": {
    "type": "object",
    "properties": {
      "warehouse_id": { "type": "string" }
    },
    "required": ["warehouse_id"],
    "additionalProperties": false
  }
}
```

A future API tool may use a reference-only target:

```json
{
  "execution_provider": "api",
  "execution_target_ref": "inventory-service-v1",
  "version": "1.0.0",
  "input_schema": {
    "type": "object",
    "properties": {},
    "additionalProperties": false
  }
}
```

A future MCP tool may use:

```json
{
  "execution_provider": "mcp",
  "execution_target_ref": "approved-inventory-mcp",
  "mcp_tool_name": "inventory.lookup",
  "version": "1.0.0",
  "input_schema": {
    "type": "object",
    "properties": {},
    "additionalProperties": false
  }
}
```

The provider-neutral registry accepts the `execution_provider` and `execution_target_ref` values from the existing JSON config for non-n8n tools. The typed execution contract and durable payload support are implemented in Phase 134. API/MCP target resolution and adapters are not yet implemented. The referenced targets must be resolved from trusted server-side configuration/secret stores; never accept endpoint URLs, bearer tokens, API keys, or arbitrary headers directly from a model-generated tool call.

## Incremental implementation sequence

1. Add parser/contract tests first: absent provider means n8n; explicit n8n retains existing behavior; unsupported provider and missing target fail closed.
2. Add a provider-neutral target reference to the application contract while retaining `workflow_id` for n8n compatibility.
3. Update `SupabaseToolRegistry` so only n8n tools require `workflow_registry`; all providers retain organization scoping and role/risk checks.
4. Version the executor payload additively. Keep operation-handler support for existing durable payload versions and reject target drift.
5. Add API adapter using server-side endpoint references and SSRF controls.
6. Add MCP adapter using an approved connection registry, tool allowlist, tenant/user scope, and explicit approval/metering rules.
7. Add local tool catalog using explicit callable registration.
8. Run unit tests, contract tests, disposable database replay, and compatibility tests against representative existing n8n tool definitions before any production rollout.

## Non-goals and safety boundaries

- Do not delete, rename, rewrite, import, activate, publish, or disable any existing n8n workflow.
- Do not remove `workflow_registry` or `workflow_id` during the compatibility period.
- Do not create or apply a database migration based on this ADR alone.
- Do not introduce tenant-controlled arbitrary URLs, shell execution, dynamic imports, unrestricted MCP servers, or secrets in JSON configuration.
- Do not change production secrets, Supabase settings, Cloudflare bindings, n8n credentials, workers, schedulers, billing, or deployments.
- Do not merge PR #4.

## Current evidence and blockers

- `ToolDefinition` and `ProviderRoutingExecutor` recognize the four provider names.
- `SupabaseToolRegistry` still requires `workflow_key` and a matching enabled `workflow_registry.n8n_workflow_id` for every tool.
- The n8n adapter retains HTTPS-only webhook calls, `X-DANG-Gateway-Key`, bounded timeout, redirects disabled, and the shared result contract.
- The n8n adapter has dedicated tests for its header, request payload, response validation, HTTPS/secret requirements, redirect handling, and invalid payload values.
- The canonical historical migration source files remain unrecovered. Do not invent table/RPC definitions. The proposed use of existing JSON config avoids a new column requirement, but any future SQL constraint, index, RPC, or RLS change still requires exact schema evidence.
- No tests were run as part of this ADR. No production or database changes were performed.

## Acceptance gates

- All legacy n8n registry fixtures resolve exactly as before.
- A provider without an allowlisted target is never executed.
- Cross-tenant target references are rejected.
- Risk and role checks are identical across providers.
- Approval snapshot and operation fingerprint bind the provider and target.
- Old durable operation payload versions remain readable.
- Timeout, malformed response, and lost response produce a non-terminal/unknown outcome, not a blind retry.
- CI, disposable PostgreSQL replay, and provider contract tests pass before rollout.


## Implementation references

- Phase 133: `docs/architecture/PHASE_133_PROVIDER_NEUTRAL_REGISTRY_COMPATIBILITY_2026-11-30.md`
- Phase 134: `docs/architecture/PHASE_134_VERSIONED_PROVIDER_TARGET_REFERENCES_2026-11-30.md`

- Phase 135 adds a tenant-scoped API executor and runtime routing while preserving the n8n adapter: `docs/architecture/PHASE_135_ALLOWLISTED_TENANT_SCOPED_API_EXECUTOR_2026-11-30.md`. Production egress policy and live idempotency/reconciliation validation remain required.

- Phase 136 adds an optional tenant-scoped MCP Streamable HTTP JSON-RPC adapter using server-owned DANG-tool-to-remote-tool bindings; n8n remains unchanged. GET-based server event streams/progress delivery, OAuth/per-user delegation, and live MCP interoperability remain explicit follow-up gates: `docs/architecture/PHASE_136_TENANT_SCOPED_ALLOWLISTED_MCP_EXECUTOR_2026-11-30.md`.

- Phase 137 makes n8n an optional runtime provider while preserving it when configured; API/MCP-only and no-external-provider Agent Core startup are supported, and missing selected adapters fail closed: `docs/architecture/PHASE_137_N8N_OPTIONAL_PROVIDER_RUNTIME_2026-11-30.md`.

- Phase 138 allows explicit server-code async LocalFunctionExecutor registrations in the default Supabase runtime without dynamic imports or database/model-selected callables: `docs/architecture/PHASE_138_LOCAL_TOOL_RUNTIME_REGISTRATION_2026-11-30.md`.
