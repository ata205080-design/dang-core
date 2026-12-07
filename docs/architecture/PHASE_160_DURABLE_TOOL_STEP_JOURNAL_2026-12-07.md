# Phase 160 — Durable Tool Step Intent and Outcome Journal

Date: 2026-12-07
Branch: `feat/agent-harness-completion`
Base: `feature/operation-ledger-outbox`
Status: **IMPLEMENTED AND VERIFIED IN CI AS AN ISOLATED JOURNAL — not wired into AgentCore**

## Purpose

Add a fail-closed persistence boundary that records a tool-step intent before dispatch and records its classified outcome afterward. A run with an unresolved intent must not append another tool intent. This is the next prerequisite for safe AgentCore wiring and crash recovery.

## Implementation

`apps/api/src/dang/core/durable_step_journal.py` adds `DurableStepJournal`.

### Before dispatch

- Validates run/tenant identity, lease token, step/tool identifiers, target reference, and SHA-256 idempotency key.
- Reads the existing ordered run-step state and validates contiguous indexes.
- Blocks a new intent while a prior Harness tool intent remains `running` or `awaiting_approval`.
- Computes a canonical SHA-256 digest of tool arguments in memory.
- Persists only schema version, step ID, tool ID/version, and argument digest with status `running`, under the current lease token.
- Returns a typed in-memory intent only after the persistence RPC confirms success.

### After dispatch classification

- Requires the exact lease token that created the intent.
- Updates the same step index with one of `succeeded`, `failed`, `skipped`, or `awaiting_approval`.
- Stores only a digest of any result payload, not the raw tool output.
- Persists external execution ID and controlled error code as separate metadata fields.
- Fails closed if the database rejects the update or the lease fence is stale.

## Tests

`tests/test_durable_step_journal.py` covers intent-before-dispatch semantics, digest-only argument/result persistence, unresolved-intent blocking, lease-token matching, and fail-closed writes.

## Verification

Successful GitHub Actions runs for current feature-branch commit `f7564e049c0c014dc1020ded0731573ab2b46b7c`:
- Python Quality `47777084310`: test and baseline-replay jobs completed successfully. Python tests, lint, all feature SQL migrations/tests, and seven-migration baseline replay passed.
- Squid Egress Proxy Runtime `47777084345`: completed successfully.

## Explicit non-integration boundary

This journal is not yet called from AgentCore. It does not itself execute tools, retry tools, renew leases, restore output values for dependent plan steps, or classify ambiguous provider outcomes. A crash after dispatch but before outcome persistence leaves a durable `running` intent; recovery must verify the external effect or quarantine it, never blindly re-dispatch it.

No live Supabase migration, deployment, worker activation, scheduler activation, secret change, or PR merge is performed.
