# Phase 161 — Durable Run Lease Renewal and Terminal Lifecycle

Date: 2026-12-07
Branch: `feat/agent-harness-completion`
Base: `feature/operation-ledger-outbox`
Status: **IMPLEMENTED AND VERIFIED IN CI — not wired into AgentCore**

## Purpose

Extend the existing DurableRunCoordinator so the foreground lifecycle can renew, release, and atomically finalize the exact run lease it acquired. Preserve the existing create-or-get compatibility path and keep all mutations fenced by the same worker identity and lease token.

## Changes

- The persistence protocol now includes `renew_run_lease`, `release_run_lease`, and `finish_agent_run`.
- `renew_lease` verifies run identity, worker identity, exact token continuity, and a future timezone-aware expiry.
- `release_lease` releases only the coordinator's current run/worker/token tuple and requires explicit database confirmation.
- `finish_run` accepts only terminal database states and calls the Phase 157 atomic RPC. Successful runs cannot carry an error code; all other terminal states require a bounded error code.
- A rejected or malformed persistence response fails closed; no local success is inferred.
- Existing legacy in-memory store support and new Supabase RPC support remain intact.

## Tests

`tests/test_durable_run_lifecycle.py` covers exact token continuity on renewal, stale token rejection, release confirmation, atomic terminal RPC arguments, non-terminal status rejection, error-code requirements, and database rejection.



## Verification

Successful GitHub Actions runs for feature-branch commit `4a9a3030242eb07d3430d7cf03b7564667087231`:
- Python Quality `47777726479`: test and baseline-replay jobs completed successfully. Lease lifecycle unit tests, Python suite, lint, feature SQL chain, and baseline replay passed.
- Squid Egress Proxy Runtime `47777726599`: completed successfully.

## Explicit non-integration boundary

This phase does not inject the coordinator into AgentCore, start background heartbeats, or decide when a waiting/approval run should release or reacquire its lease. It also does not activate any worker or scheduler. Those decisions require the Harness wait-state and checkpoint recovery design.

No live Supabase migration, deployment, worker activation, scheduler activation, secret change, or PR merge is performed.
