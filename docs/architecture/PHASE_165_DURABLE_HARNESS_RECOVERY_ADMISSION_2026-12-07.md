# Phase 165 — Durable Harness Recovery Admission Handler

Date: 2026-12-07
Branch: `feat/agent-harness-completion`
Base: `feature/operation-ledger-outbox`
Status: **IMPLEMENTED AND VERIFIED IN CI AS A RECOVERY ADMISSION LAYER — not wired into AgentCore**

## Purpose

Combine durable run acceptance/lease ownership, the existing read-only recovery planner, and the validated resume-envelope coordinator. This layer decides whether a run may be planned, resumed, must wait, or requires manual review. It never dispatches tools.

## Recovery flow

1. Create/replay the actor-bound run using the canonical request fingerprint.
2. Acquire the current run lease before inspecting durable execution state.
3. Inspect the append-only run-step journal.
4. For a new run with no steps, return `PLAN_REQUIRED` while retaining the lease.
5. For checkpoint-only or completed-step runs, restore the validated resume envelope against current tools and role, then return `RESUMABLE` with the lease.
6. For approval/external-execution wait states, release the lease and return `WAITING`.
7. For ambiguous running intents, missing/corrupt checkpoints, unverified external evidence, or retry paths without provider idempotency verification, release the lease and return `MANUAL_REVIEW`.
8. If another worker owns the lease, return `BUSY` without inspecting or dispatching.

## Safety guarantees

- No tool execution or automatic retry exists in this handler.
- A running Harness intent without an external execution ID goes to manual review; the provider observer is not called with guessed identifiers.
- A successful provider status without verified result evidence remains manual review.
- Resume requires a valid checkpoint and current tenant/actor/request/tool authorization.
- Waiting and manual-review outcomes release the exact lease token; release failure is surfaced.

## Tests

`tests/test_durable_recovery.py` covers new-run planning admission, checkpoint-only restoration, ambiguous running intent quarantine, approval wait/release, and busy-lease rejection.



## Verification

Successful GitHub Actions runs for feature-branch commit `b542394f7fb0b71b2b7570e5b0b2c3aba6e5cebf`:
- Python Quality `47779419538`: full Python suite, lint, all feature SQL migration tests, and baseline replay passed.
- Squid Egress Proxy Runtime `47779419464`: completed successfully.



## Additional crash-boundary protection

Before returning `RESUMABLE`, the handler now compares the successful `harness.tool_intent.v1` step IDs with the completed-step IDs restored from the latest checkpoint. If a tool result was journaled successfully but the checkpoint was not updated before a crash, the sets differ and the handler releases the lease and returns `MANUAL_REVIEW`. This prevents replay of a side effect whose success was persisted after the last checkpoint.

## Verification

Successful GitHub Actions runs for feature-branch commit `b64ae90c5ac802dd7737a58b5f383709130f407a`:
- Python Quality `47779905906`: full Python suite, lint, all feature SQL migration tests, and baseline replay passed.
- Squid Egress Proxy Runtime `47779905401`: completed successfully.

## Explicit non-integration boundary

This handler is not called by AgentCore or a background worker. It does not implement external evidence retrieval/verification, provider idempotency lookup, lease heartbeat scheduling, or side-effect execution. Those remain separate gates before production recovery activation.

No live Supabase migration, deployment, worker activation, scheduler activation, secret change, or PR merge is performed.
