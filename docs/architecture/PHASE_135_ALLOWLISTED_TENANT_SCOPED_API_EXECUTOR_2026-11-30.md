# Phase 135 — Allowlisted Tenant-Scoped API Executor

Date: 2026-11-30
Branch: `feature/operation-ledger-outbox`

## Objective

Add a controlled HTTP API execution provider without allowing model output or tenant tool arguments to select arbitrary network destinations. Preserve the existing external integration provider route.

## Implemented

### API adapter

Added `apps/api/src/dang/tools/adapters/api.py`:

- Resolves a target only by the pair `(organization_id, execution_target_ref)`.
- Uses an immutable server-side `ApiTarget` definition; no URL, host, authentication header, or secret is accepted from model-generated tool input.
- Requires HTTPS, exact hostname equality, port 443, no userinfo, query, fragment, IP-literal host, path traversal, or encoded traversal separators.
- Restricts authentication header names to `Authorization` or `X-...`; rejects CR/LF and short/oversized secrets.
- Performs DNS resolution before each request and rejects any non-public resolved address.
- Disables redirects and ambient proxy settings, applies connection/request timeouts, validates trusted UUID and tool identity fields plus finite JSON, sends the existing idempotency key, and bounds request and response bytes to at most 4 MiB each.
- Validates successful response bodies against the shared `ExecutorResult` contract.
- Treats non-2xx, malformed/oversized responses, timeouts, and transport errors as non-terminal `accepted` outcomes requiring reconciliation; it does not blindly retry after an uncertain side-effect boundary.
- Hides the configured authentication secret from the target object's representation.

### Runtime wiring

Updated `apps/api/src/dang/core/runtime_factory.py`:

- Existing external integration provider remains registered under the same provider key and is still the default/required production path.
- The runtime now uses `ProviderRoutingExecutor`; external integration provider requests continue to reach the existing `external integration providerAdapter`.
- API is registered only when a valid `DANG_API_TARGETS_JSON` catalog is configured.
- The catalog is server-owned JSON, limited to 64 KiB and 100 targets, rejects duplicate keys and duplicate per-organization references, and requires an explicit organization UUID.
- Each target references a secret environment variable matching `DANG_API_SECRET_...`; secret values are not stored in JSON or the database.
- A missing API adapter remains fail-closed; it does not fall back to external integration provider.

### Regression coverage added

- `tests/test_api_tool_executor.py`: successful API contract, unknown/model-supplied target rejection, organization isolation, private DNS rejection, redirect blocking, response-size cap, unsafe URL/header/secret rejection, and empty-catalog rejection.
- `tests/test_agent_runtime_factory.py`: confirms API can be registered while the existing external integration provider adapter remains available; checks organization-scoped target keys and secret reference validation.

## Configuration shape

The following is a shape example only; do not copy placeholder identifiers or secret values into production:

```json
[
  {
    "organization_id": "00000000-0000-4000-8000-000000000001",
    "target_ref": "inventory-api-v1",
    "url": "https://inventory.example.com/v1/tools/execute",
    "allowed_hostname": "inventory.example.com",
    "auth_header_name": "X-API-Key",
    "secret_env": "DANG_API_SECRET_INVENTORY",
    "timeout_seconds": 20,
    "max_request_bytes": 1048576,
    "max_response_bytes": 1048576
  }
]
```

The secret itself must be supplied separately through the server environment variable named by `secret_env`. The tenant's `tool_registry.config` uses `execution_provider: "api"` and the matching `execution_target_ref`; the registry remains organization-scoped.

## Important security limitations and production gates

- The DNS check rejects private, loopback, link-local, and other non-global results. DNS can still change between validation and the HTTP client's connection. Production must enforce outbound egress allowlists/network policy at the container, host, or network layer to close this rebinding window. This adapter alone is not a complete network sandbox.
- Remote APIs must implement idempotency for the supplied `Idempotency-Key` and provide an operator-verifiable reconciliation path for ambiguous outcomes. The adapter does not claim exactly-once remote side effects.
- The configured target catalog is currently server environment configuration, not a tenant-admin UI or database-backed OAuth connection manager.
- API execution is source-wired but has not been validated against a live external API.
- MCP adapter/connection registry, OAuth lifecycle, tenant/user consent, and tool allowlisting remain future work.
- Local adapter remains explicitly injectable and is not added to the default production runtime by this phase.

## Non-actions

- No external integration provider workflow or credential was changed, activated, disabled, or deleted.
- No Supabase migration, schema, RLS policy, RPC, row, storage object, or secret was changed.
- No worker, scheduler, billing, production configuration, merge, or deployment was activated.
- `main` remains unchanged; PR #4 remains open and unmerged.

## Validation status

- Source files and tests were read back from the target branch.
- Tests, Ruff, and live API integration have **not** been run successfully.
- The latest code-triggered GitHub Actions run observed for this phase, `46310585527` (commit `1f09c5e`), ended in failure with job `141495839768`, `steps: null`, and no retrievable log (`BlobNotFound`). This provides no evidence of either a source failure or a passing test run.
