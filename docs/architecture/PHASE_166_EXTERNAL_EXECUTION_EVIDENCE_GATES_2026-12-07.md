# Phase 166 — External Execution Identity and Evidence Gates

Date: 2026-12-07
Branch: `feat/agent-harness-completion`
Base: `feature/operation-ledger-outbox`
Status: **IMPLEMENTED AND VERIFIED IN TOOL JOURNAL AND READ-ONLY RECOVERY — no auto-replay**

## Purpose

Complete the provider-acceptance side of the durable tool journal. When a tool returns an accepted asynchronous execution, persist its external execution ID while keeping the tool intent unresolved. Recovery must observe the original execution, not submit it again.

## Changes

- `DurableStepJournal.attach_external_execution` updates the same running tool-intent row with the external execution ID and an accepted marker.
- The step remains `running`; attaching an external ID never marks the tool successful.
- The existing read-only `RunRecoveryCoordinator` uses the execution target reference and external execution ID to observe the provider.
- Provider states `new/running/waiting` return `WAIT_FOR_EXTERNAL_EXECUTION`.
- Provider success without verifiable result evidence returns `MANUAL_REVIEW`.
- Provider success with evidence returns `VERIFY_EXTERNAL_RESULT`; the evidence still must be validated before the step can be marked succeeded.
- Unknown or failed provider outcomes remain manual review; no automatic replay is introduced.

## Tests

`tests/test_durable_step_journal.py` covers attaching an external execution ID without completing the step. `tests/test_run_recovery.py` covers waiting on the original provider execution, rejecting success without result evidence, and requiring evidence verification before success.

## Verification

Successful GitHub Actions runs for current feature-branch commit `43e29a422602d5af48420143bd2996f3fcb94929`:
- Python Quality `47780421853`: full Python suite, lint, migration SQL chain, and baseline replay passed.
- Squid Egress Proxy Runtime `47780421938`: completed successfully.

## Explicit non-integration boundary

This phase does not implement a provider-specific evidence fetcher or cryptographic/semantic evidence verifier. Runtime currently has no trusted external execution observer implementation. Until one is added, external execution states must fail closed to manual review; no worker or scheduler is activated.

No live Supabase migration, deployment, worker activation, scheduler activation, secret change, or PR merge is performed.
