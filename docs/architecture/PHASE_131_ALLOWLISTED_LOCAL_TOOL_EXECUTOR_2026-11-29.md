# Phase 131 — Allowlisted local tool executor

Date: 2026-11-29
Branch: `feature/operation-ledger-outbox`

## Objective

Provide a safe local execution adapter without dynamic imports, shell execution, database-controlled callable resolution, or implicit provider fallback.

## Implementation

- Added `apps/api/src/dang/tools/adapters/local.py`.
- Local tools are supplied only through an explicit in-process mapping of tool IDs to async callables.
- The adapter rejects an empty allowlist, non-async handlers, invalid IDs, malformed payloads, wrong provider targets, invalid identity fields, and non-JSON input.
- The adapter reconstructs an immutable execution context from the dispatcher's authenticated payload. It does not accept a caller-supplied role or permissions outside that trusted path.
- A bounded execution timeout is configurable (1–300 seconds; default 30).
- Successful execution must return a JSON-serializable object.
- Missing tool registrations and invalid payloads fail closed.
- Timeout, handler exception, and invalid output are returned as `accepted` with a reconciliation message rather than a terminal failure. A local side effect may have occurred before the timeout/exception/invalid result; treating that as a definitive failure could permit unsafe re-execution. The existing durable operation handler maps accepted results to an ambiguous outcome for quarantine/reconciliation.

## Tests added

`tests/test_local_tool_executor.py` covers:
- Explicit allowlist invocation and trusted context propagation.
- Unregistered tool rejection without dynamic name resolution.
- Wrong provider and malformed payload rejection.
- Bounded timeout behavior.
- Non-JSON output handling as an ambiguous outcome.
- Constructor rejection of synchronous or empty registrations.
- Handler exceptions remain ambiguous and do not expose internal exception details.
- `tests/test_local_tool_dispatch_integration.py` covers end-to-end local dispatch through the shared router, dispatcher authorization, output-schema validation, and idempotent replay.

## Boundaries and status

- This adapter is not yet wired into the default runtime. The existing `build_agent_core_runtime` supports explicit custom registry/executor injection, so a reviewed caller can inject a `ProviderRoutingExecutor` containing this adapter; no default local catalog or business tool has been registered or enabled.
- It does not alter the registry or require schema changes.
- No API or MCP adapter was added.
- No migrations, Supabase data, secrets, external integration provider workflows, workers, schedulers, production settings, merge, or deployment were changed.
- Source read-back was verified after each sequential write.
- Automated tests are **not verified**. The previously observed GitHub Actions runner failures reported no job steps and runner ID 0. No local test run was performed.

## Next steps

1. Run the new contract/local executor tests and full Python quality suite on a functioning runner.
2. Add a reviewed, code-owned local tool catalog and inject it into runtime construction only after verifying runtime lifecycle and dependency wiring.
3. Add API and MCP adapters using separately reviewed endpoint/credential allowlists and tenant/user scopes.
4. Decouple database registry definitions from external integration provider after exact canonical migration recovery.
