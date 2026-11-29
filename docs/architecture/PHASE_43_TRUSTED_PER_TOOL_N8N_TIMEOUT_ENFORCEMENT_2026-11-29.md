# Phase 43 — Trusted Per-Tool n8n Timeout Enforcement
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Finding
Phase 37 identified that `ToolDefinition.timeout_seconds` was validated and loaded from the tenant tool registry but was not passed to the active `N8nAdapter`. The adapter therefore always used its constructor default of 30 seconds. Per-tool timeout policy was effectively ignored.

## Implemented
- Added `N8nAdapter.execute_with_timeout(payload, timeout_seconds=...)`.
- The adapter validates the effective timeout in the bounded 1–300 second range and creates an HTTPX timeout with a short connect timeout and the registry-defined overall read/write/pool bounds.
- Preserved `execute(payload)` as a backward-compatible method using the adapter's configured default.
- Updated `ToolDispatcher` to call `execute_with_timeout` when the configured executor supports it, passing `tool.timeout_seconds` from the trusted registry object.
- Kept compatibility for other executor implementations that expose only `execute(payload)`.
- Added a dispatcher test proving that the registry timeout reaches a timeout-aware executor.
- Added adapter tests proving the effective HTTPX timeout and rejecting values outside 1–300 seconds.

## Validation
- Isolated local validation of the connector manifest: 18 tests passed.
- Isolated local validation of the n8n per-tool timeout adapter behavior: 2 tests passed.
- The dispatcher integration test was added to the repository but was not executed as part of the isolated adapter harness.
- Full repository CI/test suite was not run in this step.

## Safety
- No database migration or Supabase change.
- No n8n workflow activation, modification, or execution.
- No webhook URL, shared secret, Cloudflare binding, or production configuration change.
- No change to the existing N8nAdapter request payload or gateway header.
- No external side effect was initiated.

## Result
The existing per-tool timeout setting now reaches the n8n HTTP client on the production adapter path, without breaking executors that implement only the legacy interface. This closes the specific Phase 37 timeout propagation gap at source level; full repository CI and live n8n execution remain separate verification gates.
