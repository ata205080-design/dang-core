# Phase 157 — Fenced Atomic Agent Run Completion

Date: 2026-12-07
Branch: `feat/agent-harness-completion`
Base: `feature/operation-ledger-outbox`
Status: **IMPLEMENTED AND VERIFIED IN DISPOSABLE CI — not production-enabled**

## Purpose

Add the terminal half of the durable run lease lifecycle before connecting AgentCore to durable runs. Completion must persist the terminal run status and release the exact lease in one database transaction. A worker that has lost its lease must not be able to finish the run.

## Database contract

The additive migration `20261207110000_dang_atomic_agent_run_completion.sql` adds service-role-only `public.finish_agent_run`.

- Accepts only terminal database states: `succeeded`, `blocked`, `failed`, and `cancelled`.
- Requires organization, run, worker identity, and the exact lease fencing token.
- Locks the run and lease rows and rejects non-running runs or expired/mismatched leases.
- Writes `status`, `error_code`, and `finished_at`, then expires the same active lease in the same transaction.
- A repeated identical terminal result is acknowledged idempotently; a conflicting terminal result is rejected.
- The RPC is unavailable to `anon` and `authenticated`; only `service_role` can execute it.

## Application adapter

`SupabaseExecutionPersistence.finish_agent_run` validates terminal status, worker identity, fencing token, and error-code requirements. It accepts only a boolean RPC result and does not silently treat malformed responses as success.

## Verification

Disposable PostgreSQL coverage is added in `supabase/tests/agent_run_completion.sql` for:
- Successful terminal persistence and timestamp.
- Lease expiry in the same completion operation.
- Identical replay and conflicting terminal replay.
- Stale worker rejection after lease-token replacement.
- Service-role-only privilege boundary.

Python adapter tests cover RPC arguments, boolean response validation, and local input rejection. The workflow applies this migration after Phase 156's actor-bound run acceptance migration.

Confirmed successful GitHub Actions runs for commit `7dbdc3df3f9e04b918977f92f427b2381de869eb`:
- Python Quality `47775423994`: test and baseline-replay jobs completed successfully. Python tests, lint, migration application, and the new fenced completion SQL test all passed.
- Squid Egress Proxy Runtime `47775423929`: completed successfully.

## Not included yet

This phase does not wire the new RPC into AgentCore, does not claim or renew leases from the foreground request path, and does not persist plan/checkpoint transitions. Those changes remain gated on a complete recovery design and crash-boundary tests. No live Supabase migration, deployment, worker activation, scheduler activation, secret change, or PR merge is performed.
