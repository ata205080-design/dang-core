# Phase 51 — n8n Execution Observer Reconciliation

## Status: existing observer reused; identity hardening source-only

### Discovery

The repository already contained a read-only n8n API observer at:

- `apps/api/src/dang/tools/adapters/n8n_observer.py`
- `tests/test_n8n_execution_observer.py`

It also already contained a recovery chain:

- `RunRecoveryCoordinator` classifies persisted running steps.
- `N8nExecutionObserver` reads one execution via n8n API GET.
- `SupabaseRecoveryActionHandler` requires an independent business-effect verifier before it marks a step succeeded.
- `RecoveryWorker` claims and renews a tenant run lease.
- `RecoveryBatchRunner` runs one explicitly invoked bounded batch; it does not start a scheduler.
- `build_recovery_batch_runner` composes these components.

A second observer module was briefly added during this phase, then removed after discovering the existing implementation. The existing observer is the single source of truth.

### Hardening

The existing observer already:
- requires HTTPS and an API key;
- uses a read-only GET endpoint with redirects disabled;
- binds the response to the expected workflow ID;
- treats missing node run data as insufficient evidence;
- returns an evidence reference only for a successful execution with node run data.

This phase adds an exact execution-ID match check as well as the existing workflow-ID check, plus a regression test for mismatched execution IDs.

### Live n8n inspection (read-only)

The following workflows were inspected and remain unpublished/inactive:

- DANG Central Execution Agent (`M7cQ53bNKkUCEHto`)
- DANG Central Agent WF-040 (`031Gf0a1eA3gttHj`)
- WF-043 Tool Executor (`KjHv067jeV1fbVnU`)
- WF-047 Workflow Recovery (`9PkKCT9Q0CCcE4Zl`)

WF-043 currently performs a fail-closed preflight and explicitly states that persistent idempotency and concrete adapters are not connected. WF-040 describes external side effects as disabled pending verified contracts and controlled integration tests.

Recent manual test executions exist for these workflows. Their n8n execution status of `success` means the workflow graph completed; it does not prove that a business side effect occurred or that a customer operation is production-ready.

### Remaining blockers

1. The canonical Supabase project does not contain the run/idempotency tables and RPCs required by the existing recovery chain.
2. The exact seven baseline migration source files still need recovery and provenance verification.
3. No application runtime wiring or verified application-side n8n API credential configuration was established in this phase. MCP access to n8n is not proof that FastAPI has an n8n API key.
4. A concrete per-tool `BusinessEffectVerifier` must independently check the business system before any recovered step is marked succeeded.
5. The recovery batch must remain explicitly invoked; no scheduler or workflow activation is authorized.

### Safety

- No n8n workflow was edited, executed, or published in this phase.
- No Supabase migration was applied.
- No recovery batch was run.
- No production runtime, Cloudflare Worker, secret, or deployment was changed.
- GitHub CI and local tests have not been run for this phase.
