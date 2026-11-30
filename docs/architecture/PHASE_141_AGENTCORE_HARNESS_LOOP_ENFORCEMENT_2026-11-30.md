# Phase 141 — AgentCore Harness and Loop Enforcement

Date: 2026-11-30
Branch: `feature/operation-ledger-outbox`

## Objective

Connect the previously independent Harness lifecycle and Loop Controller to the existing AgentCore execution path without replacing Planner, Guardrails, RAG, dispatcher, provider adapters, n8n, MCP, or the operation outbox.

## Implementation

- AgentCore creates a tenant- and actor-bound HarnessSnapshot for each request and moves it through PLANNING and RUNNING.
- The configured immutable HarnessPolicy is injected through AgentCore construction; defaults remain backward-compatible.
- Trusted runtime counters record planner and final-responder model-call invocations, tool-call attempts, and successful completed steps.
- Before every tool dispatch, AgentCore evaluates wall-clock, step, tool, model, token, and estimated-cost ceilings plus consecutive repeated-action fingerprints.
- Before final response generation, AgentCore evaluates the loop budget again, preventing a final model call after the model-call ceiling is reached.
- Budget exhaustion returns `paused`; repeated consecutive actions return `waiting_for_user`; neither dispatches the next action.
- Action fingerprints intentionally exclude plan step IDs so identical tool+argument pairs are recognized across separate plan steps. Tool idempotency keys remain request/step scoped and unchanged.
- Approval results transition the Harness to WAITING_FOR_APPROVAL. Tool failures and rejections transition to terminal FAILED/REJECTED states. Successful runs transition to COMPLETED.
- AgentRunResult now optionally carries the final in-memory HarnessSnapshot.

## Tests added

AgentCore tests cover:
- tool-call budget stops before the next dispatch;
- consecutive identical actions stop for user review;
- model-call budget stops before final response generation;
- successful run produces a completed Harness snapshot and counters;
- failed tool execution produces a terminal failed Harness state.

The prior Phase 140 Loop Controller tests remain in place.

## Important limits

- Harness snapshots are still in memory only. There is no durable run repository, database schema, resume API, or worker checkpoint/recovery in this phase.
- Provider token counts and actual monetary costs are not yet wired from Gemini/Ollama/OpenAI-compatible provider usage metadata. Current model-call counters count AgentCore planner/responder invocations; token and cost counters remain zero unless a trusted adapter supplies them.
- RAG retrieval, tool-registry loading, and planning/guardrail wall time are included only to the extent they occur after snapshot creation; snapshot creation currently occurs after tool discovery and RAG retrieval. A later request-scope middleware should start the wall clock earlier.
- A running synchronous tool call cannot be preempted by this in-process controller. Durable worker cancellation, lease fencing, and restart-safe resume are separate required work.
- This phase does not make multi-step plans durable; existing durable acceptance behavior for one independent tool remains unchanged.
- Human approval UI and authenticated user-choice resume are not implemented here.

## Verification

Source and tests were read back from the target branch. GitHub Actions execution status must be checked separately; no test pass is claimed until a job actually runs its steps and returns a successful conclusion.

## Non-actions

No SQL migration, Supabase mutation, n8n workflow/configuration change, worker activation, secret change, merge, deployment, or release was performed.
