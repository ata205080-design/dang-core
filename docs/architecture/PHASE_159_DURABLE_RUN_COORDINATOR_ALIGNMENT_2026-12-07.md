# Phase 159 — Durable Run Coordinator Adapter Alignment

Date: 2026-12-07
Branch: `feat/agent-harness-completion`
Base: `feature/operation-ledger-outbox`
Status: **IMPLEMENTED AS A PRE-FLIGHT COORDINATOR — CI verification pending; not wired into AgentCore**

## Purpose

Align the existing DurableRunCoordinator with the now-implemented Phase 156 and 157 persistence adapter contracts. Preserve the existing in-process AgentCore path and avoid dispatching any tool as part of this phase.

## Existing component retained

The existing `apps/api/src/dang/core/durable_run.py` was present before this phase. It already defined the domain-level run identity, lease validation, terminal-state recognition, and coordinator error types. This phase updates that existing module rather than replacing it or creating a duplicate coordinator.

## Changes

- The persistence protocol now matches `SupabaseExecutionPersistence.create_or_get_agent_run` and `claim_run`.
- The coordinator computes the canonical version-1 digest using Phase 158's bounded fingerprint helper.
- Only the raw 64-character digest and fingerprint version are sent to the persistence adapter; the legacy `request_fingerprint` wrapper retains its prior `sha256:v1:` output shape for compatibility.
- Actor/fingerprint conflicts fail closed with `DurableRunIdentityConflict`; no lease claim is attempted.
- Terminal runs are returned as terminal without claiming a lease.
- Busy and non-claimable leases do not authorize execution.
- Acquired leases are checked for matching run identity, worker identity, fencing token, and future timezone-aware expiry.
- The coordinator does not call RAG, Planner, Guardrails, ToolDispatcher, or any external provider.

## Tests

`tests/test_durable_run_coordinator.py` covers:
- create-or-get followed by lease claim;
- correct tenant/actor/fingerprint payload and digest-only persistence;
- conflict rejection before lease acquisition;
- busy lease behavior;
- terminal replay without claim;
- malformed request rejection before any persistence call.

## Explicit non-integration boundary

This phase does not inject the coordinator into AgentCore or runtime_factory. It does not persist plan/step checkpoints, renew leases, finalize runs, or resume a previous execution. Those remain required before production Harness activation.

No live Supabase migration, deployment, worker activation, scheduler activation, secret change, or PR merge is performed.
