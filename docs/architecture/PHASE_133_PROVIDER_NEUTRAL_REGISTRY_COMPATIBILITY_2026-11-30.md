# Phase 133 — Provider-Neutral Registry Compatibility

Date: 2026-11-30
Branch: `feature/operation-ledger-outbox`

## Objective

Start decoupling tool discovery from n8n without changing the existing database schema, removing workflow records, or disrupting legacy n8n tools.

## Source changes

### `apps/api/src/dang/tools/supabase_registry.py`

- Reads optional `config.execution_provider`.
- Defaults missing provider values to `n8n`, preserving existing tool records.
- Allows only `local`, `api`, `mcp`, and `n8n`; rejects non-string and unsupported values.
- Executes the existing tenant-scoped `workflow_registry` lookup only for `n8n`.
- Preserves the n8n workflow-enabled check, workflow risk floor, and intersection of tool/workflow roles.
- For non-n8n providers, uses the tool's tenant-scoped roles and risk level and does not query `workflow_registry`.
- Keeps input/output schema validation, approval policy, organization scope, and timeout handling in the same `ToolDefinition` contract.

### `tests/test_supabase_registry.py`

Added tests for:
- `local`, `api`, and `mcp` provider definitions loading without a workflow lookup.
- Ensuring non-n8n registry access remains organization-scoped.
- Rejecting an unknown provider.
- Retaining the existing legacy n8n registry test and workflow security tests.

## Safety and compatibility

- No SQL schema, migration, RPC, RLS policy, or Supabase data was changed.
- No existing n8n workflow or workflow registry row was edited, activated, published, disabled, or deleted.
- No provider fallback was introduced. The existing router remains fail-closed when a provider adapter is not configured.
- The API and MCP adapters are not yet implemented/configured by this phase; registry recognition does not mean these providers can execute in production.
- Local execution still requires an explicitly configured `LocalFunctionExecutor` allowlist.
- The current change does not add arbitrary endpoint URLs, credentials, or tenant-controlled network destinations.

## Validation status

- GitHub read-back confirmed the registry implementation and tests are present.
- The branch head was checked after sequential writes.
- Tests and Ruff have **not** been run for this phase. No test-pass claim is made.
- The latest known CI run on the earlier Phase 132 commit failed before reporting steps (`steps: null`); it does not validate this phase.
- `main` remains at `955e6f916d097c248818126c214b44b21b16d5a9`.
- PR #4 remains open and unmerged.

## Next gates

1. Run targeted registry and routing tests, then full Ruff/pytest CI.
2. Add a provider target reference to the typed contract and execution payload before implementing networked API/MCP adapters.
3. Preserve operation-handler support for prior durable payload versions while binding the provider target into the accepted execution snapshot.
4. Implement API and MCP adapters using server-side allowlists and secret references only.
5. Recover canonical SQL migration sources before any DB-dependent change or production rollout.
