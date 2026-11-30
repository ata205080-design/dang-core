# Phase 127 — Provider-Targeted Tool Dispatch

Date: 2026-11-29
Repository: ata205080-design/dang-core
Working branch: feature/operation-ledger-outbox

## Scope

Extend the provider-neutral injection seam with an explicit, validated execution target on each tool definition and a fail-closed adapter router. No database schema changes are included.

## Source changes

- Added `ToolDefinition.execution_provider` with the allowlisted values `local`, `api`, `mcp`, and `n8n`.
- Kept `n8n` as the backwards-compatible default and require a non-empty `workflow_id` for n8n tools.
- Supabase registry explicitly marks existing workflow-backed tools as `n8n`; it still reads the current schema and has not been decoupled from workflow_registry.
- Dispatcher payloads now include the trusted execution provider and workflow identifier.
- Added `ProviderRoutingExecutor`, which routes only to an explicitly configured adapter. Missing, malformed, or unconfigured providers fail closed; no cross-provider fallback occurs.
- Durable operation acceptance fingerprints include the execution provider and workflow target.
- Durable operation payloads use contract version 1.1 and carry the accepted provider target. The operation handler validates the payload and compares the recorded target with the current tenant-scoped registry definition before dispatch. A changed provider or workflow is rejected as `TOOL_EXECUTION_TARGET_CHANGED`.
- The handler continues to accept legacy version 1.0 operation payloads using the prior `{tool_id, version}` shape, so already-queued legacy operations are not rejected solely because the payload contract was extended.
- Synchronous idempotency fingerprints and approval fingerprints now bind to the execution target, preventing a retry or approval from silently moving to a different provider/workflow.
- Existing n8n remains the default production runtime. A custom runtime can inject a tenant-scoped registry and a `ProviderRoutingExecutor` populated with only the adapters that are actually configured.

## Regression coverage added

- Allowlisted provider values and n8n workflow requirement.
- Exact provider routing and no fallback to another adapter.
- Dispatcher-to-router integration proving that the trusted tool definition selects the adapter.
- Durable operation target mismatch rejection before execution.
- Existing Supabase registry behavior remains explicitly n8n-backed.

## What is not implemented yet

- Concrete local tool adapter catalog.
- Outbound API adapter with per-tenant credentials, OAuth/secret references, SSRF protections, quotas and audit.
- MCP connector lifecycle, capability discovery, server identity and approval controls.
- Database-backed provider target fields, migrations, admin configuration and tenant-specific adapter settings.
- Production instantiation of a multi-provider router. The runtime accepts an injected executor, but the current default path is still Supabase+n8n.

These are deliberately separate follow-up tasks. Do not enable a provider merely by setting an arbitrary string or accepting a model-selected target.

## Verification status

- Updated source and test files were fetched back from the working branch.
- Tests and Ruff have not been run successfully. The latest observed GitHub Actions run for this head (run ID `46303929698`) failed with job `141474897601` reporting `steps: null` and no job log URL. This does not establish a code-level test failure; CI execution remains unverified.
- No test-pass claim is made.

## Explicit non-actions

- No canonical Supabase migration or database mutation.
- No API/MCP credentials, OAuth grants, or external integrations configured.
- No n8n workflows, workers, schedulers, webhooks or production adapters activated.
- No merge, deployment, or release.
- The `main` branch was not intentionally modified.
