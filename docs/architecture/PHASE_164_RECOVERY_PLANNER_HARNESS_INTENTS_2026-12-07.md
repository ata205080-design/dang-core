# Phase 164 — Recovery Planner Compatibility with Durable Harness Intents

Date: 2026-12-07
Branch: `feat/agent-harness-completion`
Base: `feature/operation-ledger-outbox`
Status: **IMPLEMENTED AND VERIFIED IN CI IN READ-ONLY RECOVERY PLANNER**

## Purpose

Align the existing read-only RunRecoveryCoordinator with the new `harness.tool_intent.v1` journal records. Recovery must distinguish durable intent metadata from completed execution and must never infer that an ambiguous running intent can be replayed.

## Changes

- A running Harness tool intent with no external execution ID is classified as `MANUAL_REVIEW`, even when an execution target reference and idempotency key exist. The observer is not called because no provider execution ID is available to verify.
- A succeeded Harness tool intent is treated as completed; it is not replayed.
- A failed Harness tool intent with an idempotency key remains `RETRY_REQUIRES_ATOMIC_CLAIM`; the reason now reflects that a fresh atomic run lease claim and provider idempotency verification are required. The read-only planner itself never dispatches.
- Harness checkpoint rows remain metadata and do not become executable steps.

## Tests

`tests/test_run_recovery.py` adds coverage for running ambiguous Harness intents, succeeded intent non-replay, and failed intent retry gating.



## Verification

Successful GitHub Actions runs for feature-branch commit `f0c23c52751c5faf51e781c30ef9880a57221ca4`:
- Python Quality `47778900431`: full Python suite, lint, SQL migration tests, and baseline replay passed.
- Squid Egress Proxy Runtime `47778904817`: completed successfully.



## Verification

Successful GitHub Actions runs for feature-branch commit `f0c23c52751c5faf51e781c30ef9880a57221ca4`:
- Python Quality `47778900431`: full Python suite, lint, SQL migration tests, and baseline replay passed.
- Squid Egress Proxy Runtime `47778904817`: completed successfully.

## Explicit non-integration boundary

This phase does not implement a recovery worker or a provider-specific idempotency lookup. It does not claim leases, alter run state, write results, or dispatch/retry tools. Manual review remains the safe fallback whenever external execution cannot be proven.

No live Supabase migration, deployment, worker activation, scheduler activation, secret change, or PR merge is performed.
