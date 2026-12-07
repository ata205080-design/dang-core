# Phase 138 — Explicit Local Tool Runtime Registration

Date: 2026-11-30
Branch: `feature/operation-ledger-outbox`

## Objective

Expose the existing allowlisted LocalFunctionExecutor through the default Supabase-backed runtime without adding dynamic imports, database-defined Python functions, or model-controlled callable resolution.

## Implemented

Updated `apps/api/src/dang/core/runtime_factory.py`:

- Added optional `local_tools` parameter: a server-code-provided mapping of exact local target refs to async callables.
- When supplied with the default Supabase registry, the runtime constructs `LocalFunctionExecutor` and registers it under provider `local`.
- Local tools remain explicitly allowlisted async callables; no function names are imported or resolved dynamically from database rows or model output.
- LocalFunctionExecutor reconstructs the trusted execution context from the validated dispatcher payload and enforces the registered target-ref map.
- Local tools can run without external integration provider, API, or MCP configured.
- Supplying local tools together with a custom registry/executor pair is rejected; this avoids silently ignoring or mixing incompatible registry policies.
- An empty or invalid local tool mapping fails closed through LocalFunctionExecutor validation.

## Regression coverage

- Runtime registers explicitly supplied local functions with no external integration provider configuration.
- API-only and MCP-only runtime startup without external integration provider are covered separately in the runtime factory regression suite.
- Runtime does not register unprovided providers.
- Local functions cannot be combined with a custom registry/executor pair.
- Existing LocalFunctionExecutor tests cover target-ref allowlisting, durable contract `1.2`, timeout ambiguity, invalid output, and async-only registration.

## Non-actions

- No database-defined callable names or dynamic Python imports were introduced.
- No Supabase migration, schema, RLS policy, RPC, row, storage object, or secret was changed.
- No external integration provider workflow, API target, MCP target, worker, scheduler, billing, production configuration, merge, or deployment was activated.
- `main` remains unchanged; PR #4 remains open and unmerged.

## Validation status

- Runtime and tests were read back from the target branch.
- The latest relevant GitHub Actions run, `46313072860`, completed as failed; job `141503668240` returned `steps: null` and no job log URL. Its root cause is unknown. Tests and Ruff are therefore unverified; no test-pass claim is made.
