# Phase 182 — Harness State, Loop, and Usage Accounting Review

Date: 2026-12-08
Branch: `feat/dang-durable-runtime-wiring`
Pull request: #33 (Draft; not merged)

## State machine and checkpoint invariants

- Harness snapshots are immutable, tenant-bound, versioned objects with timezone-aware timestamps and bounded JSON checkpoints.
- Lifecycle transitions are explicitly allowlisted and use optimistic version checks. Terminal states cannot be resumed through ordinary transitions.
- Checkpoints have a 64 KiB bound and reject non-finite/non-JSON values. Sensitive-key checks run before persistence and after restoration.
- Durable checkpoints are appended under the active run lease. The store rejects stale/non-monotonic versions and does not silently fall back past a corrupt newest checkpoint.
- Resume envelopes validate against the current authorized tool catalog; tool IDs, versions, schemas, and execution bindings are rechecked rather than trusted from persisted planner output.
- Durable tool intent is journaled before dispatch. The journal stores hashes and execution metadata rather than raw tool arguments or raw tool results.

## Loop and budget controls

- The harness enforces configurable wall-time, step, tool-call, model-call, token, and estimated-cost ceilings.
- Usage deltas are trusted runtime/provider metadata, not planner-authored values, and are applied under optimistic version checks.
- Usage/cost metadata can be made mandatory with `DANG_HARNESS_REQUIRE_USAGE_METADATA` and `DANG_HARNESS_REQUIRE_COST_METADATA`; defaults remain permissive for compatibility.
- The loop checks limits before scheduling each next tool action and stops repeated consecutive action fingerprints.
- The final response is a single bounded model call (maximum 2,048 output tokens); it is accounted before the run is marked completed. The loop controller is a pre-iteration guard, not a reservation-based billing system; a single in-flight provider call can consume more than the remaining token/cost allowance before its usage is known.

## Context and sandbox boundaries

- Context management bounds knowledge and conversation separately and then enforces a total character budget. It preserves knowledge first and recent conversation tail second.
- Conversation history and retrieved knowledge are rendered as untrusted evidence, not system instructions.
- The tool sandbox validates bounded JSON request/response sizes and provider/tool identity. It is a logical payload boundary, not an OS/container isolation boundary or arbitrary-code runtime; external execution isolation remains the responsibility of the configured adapter and egress layer.
- Harness events are metadata-only; prompts, arguments, credentials, and raw tool results are excluded from the event schema.

## Pricing metadata correction

The dedicated security model now has independent pricing configuration:
- `DANG_LLM_GEMINI_SECURITY_INPUT_COST_MICROUSD_PER_1K`
- `DANG_LLM_GEMINI_SECURITY_OUTPUT_COST_MICROUSD_PER_1K`

It no longer inherits the general Gemini model's price metadata, which could misstate security-classifier cost. When the dedicated price is not configured, usage is correctly marked unpriced; deployments requiring strict cost accounting should enable `DANG_HARNESS_REQUIRE_COST_METADATA=true` and configure the security model prices.

## Findings

No confirmed state-transition, checkpoint-version, or lease-fencing bypass was identified in the reviewed harness path. The known operational limitation is that budgets are evaluated between calls, not reserved transactionally before provider execution. This is documented rather than disguised as a strict hard-spend guarantee.

## Evidence reviewed

- `apps/api/src/dang/core/harness.py`
- `apps/api/src/dang/core/harness_runtime.py`
- `apps/api/src/dang/core/loop_controller.py`
- `apps/api/src/dang/core/harness_persistence.py`
- `apps/api/src/dang/core/durable_resume.py`
- `apps/api/src/dang/core/durable_step_journal.py`
- `apps/api/src/dang/core/agent.py`
- `apps/api/src/dang/core/responder.py`
- `apps/api/src/dang/core/runtime_factory.py`
- Related harness, checkpoint, resume, loop, provider usage, and recovery regression suites.

## Safety

No runtime limits were loosened, no production data was changed, no worker was activated, and no deployment or merge was performed.
