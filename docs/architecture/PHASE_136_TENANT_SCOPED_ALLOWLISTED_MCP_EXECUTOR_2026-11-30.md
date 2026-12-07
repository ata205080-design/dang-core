# Phase 136 — Tenant-Scoped Allowlisted MCP Executor

Date: 2026-11-30
Branch: `feature/operation-ledger-outbox`

## Objective

Add an MCP execution provider alongside the existing external integration provider and API providers. Model output may select only a tenant-owned `execution_target_ref` already accepted by the registry; it cannot provide an MCP server URL, credential, or remote tool name.

## Implemented

### MCP adapter

Added `apps/api/src/dang/tools/adapters/mcp.py`:

- `McpTarget` is a fixed server-side endpoint with an immutable mapping from DANG `tool_id` to an exact remote MCP tool name.
- Target lookup uses `(organization_id, execution_target_ref)`; a target configured for one organization is not visible to another organization.
- Requires HTTPS, exact configured hostname, port 443, no userinfo, query, fragment, IP literal, path traversal, or encoded traversal separators.
- Restricts authentication headers to `Authorization` or `X-...`; credentials are hidden from object representations and reject CR/LF and unreasonable lengths.
- Resolves DNS before connection and rejects non-global addresses. Redirects and ambient proxy settings are disabled.
- Uses MCP Streamable HTTP JSON-RPC initialization, sends `notifications/initialized`, lists tools, follows bounded `tools/list` pagination, and calls only the remote tool bound to the DANG tool ID.
- Validates the remote tool input schema and arguments before making `tools/call`; schema size, nesting depth, and node count are bounded, and external schema references are rejected.
- Carries the existing operation `Idempotency-Key` on the MCP tool-call request and validates server-provided session identifiers before reuse.
- Applies request/response caps (maximum 4 MiB), bounded timeouts, JSON finite-number validation, session-ID length/character checks, and strict response shape validation.
- A lost or ambiguous tool-call response, redirect, non-definitive HTTP response, or MCP tool error is returned as non-terminal `accepted` for reconciliation rather than an automatic retry.
- Does not dynamically discover arbitrary servers or tools from model/user input.

### Runtime wiring

Updated `apps/api/src/dang/core/runtime_factory.py`:

- Added optional `DANG_MCP_TARGETS_JSON` server-side catalog.
- Catalog is limited to 64 KiB and 100 targets, rejects duplicate JSON keys and duplicate per-organization target refs, and requires organization UUIDs.
- Each MCP target must provide explicit `tool_bindings` and a secret environment reference in the `DANG_MCP_SECRET_...` namespace.
- MCP adapter is registered only when a valid catalog exists. Missing MCP configuration fails closed through the provider router.
- Existing external integration provider remains registered and unchanged; API remains optional and independently registered. No provider falls back to another provider.

### Durable contract compatibility correction

During the MCP integration review, the dispatcher/operation ledger contract was rechecked across all non-external integration provider adapters. Durable provider-target operations use contract `1.2`, while the API and local adapters previously accepted only their synchronous/legacy versions. Updated both adapters to accept the durable `1.2` shape without changing legacy behavior, and added dedicated API/local regression tests. MCP already consumes the durable `1.2` contract.

### Regression coverage added

- `tests/test_mcp_tool_executor.py`: JSON-RPC initialize/list/call sequence, exact tool binding, tenant isolation, private DNS rejection, remote schema validation, bounded pagination, redirect and timeout ambiguity, SSE response parsing, immutable bindings, secret/idempotency headers.
- `tests/test_api_tool_executor.py` and `tests/test_local_tool_executor.py`: explicit durable contract `1.2` compatibility coverage.
- `tests/test_agent_runtime_factory.py`: optional MCP runtime registration, organization-scoped target keys, secret reference namespace validation, and preservation of external integration provider.
- `tests/test_provider_routing_executor.py`: MCP dispatches only to MCP adapter without API/external integration provider fallback.

## Configuration shape

Example only; replace the organization UUID, host, tool bindings, and secret reference with reviewed values:

```json
[
  {
    "organization_id": "00000000-0000-4000-8000-000000000001",
    "target_ref": "mcp-inventory-v1",
    "url": "https://mcp.example.com/mcp",
    "allowed_hostname": "mcp.example.com",
    "auth_header_name": "Authorization",
    "secret_env": "DANG_MCP_SECRET_INVENTORY",
    "tool_bindings": {
      "inventory.adjust": "adjust_stock",
      "inventory.read": "read_stock"
    },
    "timeout_seconds": 20,
    "max_request_bytes": 1048576,
    "max_response_bytes": 1048576
  }
]
```

The value of `DANG_MCP_SECRET_INVENTORY` must be supplied separately by the server's secret manager/environment. Never put the secret value in the JSON catalog or a tenant-editable field. The tenant's `tool_registry.config` uses `execution_provider: "mcp"` and the matching `execution_target_ref`; the remote MCP tool name is selected only by the server-owned `tool_bindings`.

## Protocol and production limitations

- The adapter supports JSON and SSE responses to Streamable HTTP POST requests. Its bounded SSE parser returns the matching JSON-RPC response and ignores unrelated progress/notification events. It does not open a separate GET event stream for server-initiated notifications or expose progress events to the caller.
- Authentication is currently a server-managed static secret/header per organization target. OAuth authorization-code lifecycle, refresh, revocation, per-user delegated tokens, and consent UI are not implemented.
- The application authenticates the user, checks active organization membership, roles, approvals, and tool policy before dispatch. The external MCP server currently receives the configured connector credential, not an individual user's delegated identity. Per-user downstream authorization requires the OAuth phase.
- DNS is checked before each request, but DNS can change between validation and connection. Production must enforce outbound egress allowlists/network policy at the container, host, or network layer. This adapter alone is not a complete network sandbox.
- The remote MCP server must honor the supplied `Idempotency-Key` to deduplicate side effects and expose an operator-verifiable reconciliation path. Exactly-once remote execution is not claimed.
- MCP server capabilities beyond tools (resources, prompts, sampling, elicitation, roots, notifications, and progress streaming) are not implemented.
- The adapter is source-wired but has not been validated against a live MCP server.

## Non-actions

- No existing external integration provider workflow, credential, activation, or runtime configuration was changed.
- No Supabase migration, schema, RLS policy, RPC, row, storage object, or secret was changed.
- No worker/scheduler, billing, production configuration, merge, or deployment was activated.
- `main` remains unchanged; PR #4 remains open and unmerged.

## Validation status

- Source files and tests were read back from the target branch.
- Tests, Ruff, protocol interoperability, and live MCP integration have not been run successfully.
- The latest integrated test-triggered GitHub Actions run observed, `46312391593`, completed as failed; job `141501533876` returned `steps: null` and no job log URL. The failure reason is therefore unknown. No test-pass claim is made for this phase.
