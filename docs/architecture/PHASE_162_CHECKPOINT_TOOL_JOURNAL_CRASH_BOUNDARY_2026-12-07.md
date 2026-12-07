# Phase 162 — Checkpoint and Tool Journal Crash-Boundary Integration

Date: 2026-12-07
Branch: `feat/agent-harness-completion`
Base: `feature/operation-ledger-outbox`
Status: **IMPLEMENTED AS A CROSS-ADAPTER TEST — CI verification pending; not wired into AgentCore**

## Purpose

Prove that the append-only Harness checkpoint store and the durable tool-step journal share one monotonically increasing run-step sequence. Exercise the critical crash boundary where an intent is persisted but the external result has not yet been recorded.

## Integration tests

`tests/test_durable_harness_journal_integration.py` combines the existing `SupabaseHarnessCheckpointStore` and the new `DurableStepJournal` over one run-step persistence fake.

1. **Normal sequence:** checkpoint → tool intent → tool outcome → checkpoint. The resulting indexes must be contiguous and the newest checkpoint must restore.
2. **Crash after intent:** persist a checkpoint, then a running tool intent without an outcome. Recovery can still load the prior checkpoint, but a second intent for the same run is blocked until the first intent is classified.

The tests also ensure both adapters use the same lease token and append/update only the intended step index.

## Safety boundary

This proves the local persistence-adapter contract, not external provider reconciliation. A running intent after a crash is ambiguous. A production recovery handler must inspect the provider/external execution identity or quarantine the run for manual review; it must never replay the tool just because the prior result is missing.

No AgentCore wiring, live database migration, deployment, worker activation, scheduler activation, secret change, or PR merge is performed.
