# Phase 126 — Provider-Neutral Tool Runtime Injection Seam

Date: 2026-11-29
Repository: ata205080-design/dang-core
Working branch: feature/operation-ledger-outbox

## Scope

Introduce a source-only extension seam so Agent Core can be constructed with a trusted non-external integration provider tool registry and executor without requiring external integration provider environment variables. Preserve the existing Supabase registry + external integration provider runtime as the default.

## Source changes

- Made the legacy `ToolDefinition.execution_target_ref` optional while retaining non-empty validation when supplied. Existing Supabase registry records still populate it.
- Added paired optional `tool_registry` and `tool_executor` injection arguments to `build_agent_core_runtime`. Supplying only one is rejected.
- When both custom dependencies are supplied, the runtime skips external integration provider URL/secret construction and uses the injected registry/executor.
- When neither is supplied, the existing production path remains unchanged: `SupabaseToolRegistry` plus `external integration providerAdapter`, including HTTPS and strong-secret validation.
- The same `ToolDispatcher`, Supabase execution persistence, approval checks, idempotency, output-schema validation, guardrails and optional durable operation worker remain in place.
- Documented the trust boundary: an injected registry must enforce organization scoping and return trusted, policy-complete tool definitions.

## Regression coverage added

- Tool definitions without legacy workflow IDs.
- Dispatcher execution with a custom tool definition and a null legacy workflow ID.
- Runtime construction with an injected registry/executor and no external integration provider environment variables.
- Rejection when only one of the custom registry/executor pair is supplied.
- Existing external integration provider runtime tests continue to assert the default Supabase+external integration provider path.

## Explicit limitation

This is an injection seam, not the complete provider registry. The current `SupabaseToolRegistry` still loads `workflow_registry.execution_target_ref` and remains external integration provider-specific. Per-tool provider selection, versioned local/API/MCP target configuration, and database-backed routing must wait until the exact canonical historical SQL migrations are recovered and the registry schema can be changed safely. No replacement schema or migration was invented.

## Verification status

- Changed source and test files were fetched back from the feature branch and checked.
- Tests and Ruff have not been run successfully.
- The branch's recent GitHub Actions runs have returned failed jobs with empty step lists and unavailable logs; CI execution remains unverified. No test-pass claim is made.

## Explicit non-actions

- No canonical Supabase migration or database mutation was performed.
- No external integration provider workflow, worker, scheduler, webhook, or external provider was activated.
- No secrets, production data, storage, or billing state were changed.
- No merge, deployment, or release was performed.
- The `main` branch was not intentionally modified.
