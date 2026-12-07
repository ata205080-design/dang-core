# Phase 140 — Bounded Agent Loop Controller

Date: 2026-11-30
Branch: `feature/operation-ledger-outbox`

## Scope

Adds a side-effect-free Loop Controller on top of the Phase 139 Harness contract. It does not replace AgentCore, Planner, Guardrails, tool dispatch, external integration provider, MCP, or the operation outbox.

## Changes

- Added `HarnessSnapshot.policy` as an immutable, validated `HarnessPolicy` field. Existing snapshots retain safe defaults through Pydantic's default factory.
- Added `dang.core.loop_controller` with explicit decisions: continue, pause for budget, and stop repeated action.
- Enforces the run's wall-clock, completed-step, tool-call, model-call, token, and estimated-cost ceilings before scheduling another iteration.
- Detects repeated action fingerprints in a bounded recent window to prevent unproductive loops.
- Uses the trusted Harness counters and policy; model-provided values are not accepted as authoritative usage.
- Rejects naive timestamps and timestamps preceding run creation.
- Evaluation is pure and does not mutate the Harness snapshot.
- Added trusted usage metering with immutable counter updates, optimistic version checks, and RUNNING-state enforcement.
- Added lifecycle mapping: budget exhaustion pauses the run; repeated-action detection moves it to WAITING_FOR_USER; continue requires a current RUNNING snapshot.

## Boundaries and limitations

- The controller now maps decisions to in-memory Harness lifecycle states, but it does not itself persist state, pause a worker, present a user interface, or resume a run. Those require the later durable run orchestrator and Human-in-the-Loop integration.
- The current phase uses the in-memory Harness snapshot. Durable policy/counter persistence must be implemented with the recovered canonical schema, not by inventing Supabase migrations.
- Usage counters can be incremented through the new trusted metering contract, but AgentCore model/tool/provider adapters are not yet wired to call it. Token and cost values therefore remain unmetered until provider usage metadata and pricing are connected.
- Repeated fingerprints are a safety signal, not semantic proof of an infinite loop. The orchestration layer should checkpoint and expose a safe review/stop decision.

## Tests added

`tests/test_loop_controller.py` covers normal continuation, each usage ceiling, wall-clock ceiling, repeated and non-consecutive action fingerprints, snapshot immutability, and timestamp validation.

Additional tests cover trusted metering, stale-version rejection, state fencing, and loop-decision lifecycle mapping. Tests and Ruff were not executed as part of this source-only change. No CI success is claimed.

## Non-actions

- No canonical SQL or Supabase migration was created or executed.
- No external integration provider workflows, credentials, or runtime configuration were changed.
- No workers or schedulers were enabled.
- No production secrets or provider endpoints were changed.
- No merge, deployment, or release was performed.
