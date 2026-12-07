# Phase 130 — Provider-neutral executor result contract

Date: 2026-11-29
Branch: `feature/operation-ledger-outbox`

## Objective

Remove the dispatcher's implicit dependency on an external integration provider-shaped result object before adding local, API, or MCP execution adapters.

## Source changes

1. Added `ExecutorResult` in `apps/api/src/dang/tools/contracts.py` as the shared, strict result contract for every provider.
2. The contract accepts only `accepted`, `succeeded`, and `failed` outcomes; validates the required result/error payload for each outcome; rejects unknown fields; and bounds execution ID, error code, and message lengths.
3. Enabled attribute-based normalization so existing adapter/test result objects can be validated at the boundary without requiring an immediate all-at-once adapter rewrite.
4. Changed `external integration providerResult` to a backwards-compatible subclass of `ExecutorResult`; external integration provider keeps its existing response field names and HTTP/authentication behavior.
5. Changed `ProviderExecutor` and `ProviderRoutingExecutor` return annotations to the shared contract.
6. Changed `ToolDispatcher` to normalize every executor response through `ExecutorResult.model_validate` before inspecting its status, result, or execution ID. Existing output-schema validation, idempotency persistence, approval checks, and error mapping remain in place.
7. Added `tests/test_executor_result_contract.py` for success, accepted, failure validation, contradictory outcomes, unknown fields, and legacy attribute-object normalization.

## Safety boundaries

- No arbitrary local function execution was introduced.
- No API or MCP network adapter was introduced.
- No provider fallback was introduced.
- Tool authorization, tenant scope, approval snapshots, output-schema validation, idempotency reservation/completion, and operation ledger behavior were not intentionally changed.
- No database schema, migration, Supabase data, secrets, external integration provider workflow, worker, scheduler, or production setting was changed.
- No PR merge or deployment was performed.

## Verification

The following source files were fetched back from the target branch and checked after each sequential write:

- `apps/api/src/dang/tools/contracts.py`
- `apps/api/src/dang/tools/adapters/external integration provider.py`
- `apps/api/src/dang/tools/dispatcher.py`
- `apps/api/src/dang/tools/adapters/routing.py`
- `tests/test_executor_result_contract.py`

The branch head after these changes is `e6a82a3f65c8b0e8b1455124b53ca49129c09f8e`.

Automated tests are **not verified**. GitHub Actions run `46305561112` completed as failure in approximately one second; its only job had `steps: []`, `runner_id: 0`, and no runner name. This is evidence that the job did not report execution steps, not evidence of a source test failure or a passing test suite. No local test run was performed.

## Remaining work

1. Execute tests and Ruff on a functioning runner.
2. Add a dedicated, explicit allowlist-backed local executor; never import a module or resolve a callable from model/database-supplied strings.
3. Add separately configured API and MCP adapters with tenant/user-scoped credentials, allowlisted destinations, timeouts, quotas, and audit.
4. Decouple the tool registry from external integration provider only after the missing canonical historical migrations are recovered and the actual registry schema is verified.
