# Phase 65 — n8n Ambiguous Outcome Quarantine

Date: 2026-11-29

## Finding

The n8n adapter sends an external side-effecting HTTP POST. A timeout, connection loss, non-success HTTP response, malformed JSON, or invalid response contract after the POST has been attempted does not prove that n8n failed to start the workflow. The remote workflow may have started while the response was lost or malformed.

Before this phase, those exceptions could reach the dispatcher's generic executor-failure path and be persisted as terminal `failed`. A later request with the same idempotency key could then replay or re-execute an operation whose real external outcome was unknown.

A second gap existed when an executor returned `accepted` without an execution ID: the accepted result could not be reconciled against the n8n execution API.

## Changes

1. Added `ExternalExecutionUncertain` to the shared tool contracts.
2. Updated `N8nAdapter.execute_with_timeout` so errors after attempting the POST are converted to `ExternalExecutionUncertain`. This includes transport/HTTP errors, invalid JSON, and invalid n8n response payloads. The adapter does not retry the POST.
3. Updated `ToolDispatcher` to convert this exception into a durable `accepted` result with error code `EXTERNAL_EXECUTION_UNCERTAIN`. The existing accepted-state persistence path is used; terminal completion is not written.
4. If an executor returns `accepted` without a non-empty execution ID, the dispatcher persists it as accepted with `EXTERNAL_EXECUTION_REFERENCE_MISSING`. It is quarantined for manual reconciliation and never automatically retried.
5. Added regression tests for redirect/HTTP errors, server errors, malformed response bodies, unknown response contracts, transport timeout, durable uncertain-state persistence, and accepted responses without an execution ID.
6. Added the changed adapter, contracts, dispatcher and focused tests to the CI Ruff scope.

## Safety properties

- No automatic retry is introduced.
- Ambiguous POST outcomes are not marked terminal failed.
- The durable accepted row remains non-terminal and is returned as in progress on duplicate requests.
- A missing execution ID is explicitly visible as a manual-reconciliation condition.
- Explicit n8n `failed` responses with a valid stable error code remain terminal failures.
- Existing gateway authentication and no-redirect behavior are preserved.

## Verification status

- All modified source/test/workflow/document files were fetched back from the safe integration branch after writes.
- Tests and Ruff have not run locally in this environment.
- GitHub Actions currently terminates jobs with `runner_id=0` and zero steps; no test execution can be inferred from those runs.
- No Supabase migration or database operation was executed. No n8n workflow, credential, Cloudflare/Neon setting, payment setting, scheduler, secret, production deployment, merge, or PR was changed.

## Gate

Phase 65 is source-updated but **not verified/frozen**. Required before freeze: run the adapter and dispatcher regression suites, run the full API test suite and Ruff, then test against an isolated n8n instance with a controlled webhook that accepts the POST but drops/delays the response. Confirm that duplicate idempotency requests remain quarantined and do not produce a second workflow execution. Production changes require separate explicit approval.
