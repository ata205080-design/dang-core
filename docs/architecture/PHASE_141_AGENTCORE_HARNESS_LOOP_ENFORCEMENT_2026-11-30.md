# Phase 141 — AgentCore Harness and Loop Enforcement

Date: 2026-11-30
Branch: `feature/operation-ledger-outbox`

## Objective

Connect the Harness lifecycle and Loop Controller to the existing AgentCore execution path without replacing Planner, Guardrails, RAG, dispatcher, provider adapters, external integration provider, MCP, or the operation outbox.

## Implementation

- AgentCore creates a tenant- and actor-bound HarnessSnapshot for each request and moves it through PLANNING and RUNNING.
- The configured immutable HarnessPolicy is injected through AgentCore construction; defaults remain backward-compatible.
- Trusted runtime counters record planner and final-responder model-call invocations, tool-call attempts, and successful completed steps.
- Before every tool dispatch, AgentCore evaluates wall-clock, step, tool, model, token, and estimated-cost ceilings plus consecutive repeated-action fingerprints.
- Before final response generation, AgentCore evaluates the loop budget again.
- Budget exhaustion returns `paused`; repeated consecutive actions return `waiting_for_user`; neither dispatches the next action.
- Action fingerprints exclude plan step IDs so identical tool+argument pairs are recognized across separate plan steps. Tool idempotency keys remain request/step scoped.
- Approval results transition the Harness to WAITING_FOR_APPROVAL. Tool failures and rejections transition to terminal FAILED/REJECTED states. Successful runs transition to COMPLETED.
- AgentRunResult carries the final in-memory HarnessSnapshot.

## Provider usage metering

- Added request-local, context-isolated model usage capture at the ModelRouter boundary.
- Gemini, Ollama and OpenAI-compatible adapters already expose input/output token metadata; the router now records it without storing prompts or generated content.
- ProviderCapabilities accepts optional input/output price rates in micro-USD per 1,000 tokens. Cost is calculated only when both rates are explicitly configured.
- Runtime configuration exposes bounded Harness limits through `DANG_HARNESS_*` settings and provider pricing through `DANG_LLM_{GEMINI,OPENAI,OLLAMA}_{INPUT,OUTPUT}_COST_MICROUSD_PER_1K`.
- `.env.example` documents the budget, fail-closed metadata, provider and pricing settings; no real credentials or prices were added.
- Missing token metadata and missing price rates are tracked separately.
- HarnessPolicy can require token usage metadata or pricing metadata. When required data is absent, Loop pauses before the next tool or final model call.
- Price rates are intentionally not hardcoded because provider prices change. Estimated cost remains zero/unpriced until deployment configuration supplies current rates.

## Tests added

AgentCore tests cover tool-call budget stops, repeated actions, model-call budget stops, success and failure lifecycle states, and fail-closed usage metadata policy. Agent API tests verify the safe Harness summary is returned without checkpoint payload. Runtime-factory tests cover budget parsing, bounds, and provider price configuration.
Provider usage tests cover token/cost aggregation, missing metadata, missing pricing, context isolation, and ModelRouter-level capture.
Loop tests cover metadata-required pause behavior.

## Important limits

- Harness snapshots are still in memory only. There is no durable run repository, database schema, resume API, or worker checkpoint/recovery in this phase.
- A running synchronous tool call cannot be preempted by this in-process controller. Durable worker cancellation, lease fencing, and restart-safe resume remain required.
- Multi-step plans remain synchronous; existing durable acceptance for one independent tool is unchanged.
- Human approval UI and authenticated user-choice resume are not implemented.
- Wall-clock timing starts at AgentCore request entry, before tool discovery and RAG retrieval, and is checked before each next tool/final model call.
- Model-call counters count successful AgentCore planner/responder invocations; failed provider attempts are not yet separately metered.

## Verification

Source and tests were read back from the target branch. GitHub Actions jobs associated with the source commits returned failure but exposed no steps and no downloadable logs (BlobNotFound). No test pass is claimed.

## Non-actions

No SQL migration, Supabase mutation, external integration provider workflow/configuration change, worker activation, secret change, merge, deployment, or release was performed.


## Follow-up — terminal lifecycle parity (2026-11-30)

- Corrected three pre-dispatch early-return paths in AgentCore so the Harness state matches the returned run status: unmet dependencies transition to FAILED, missing tool definitions transition to REJECTED, and argument-binding failures transition to FAILED.
- Each transition records the same bounded error code returned by AgentRunResult; no tool dispatch is added to these paths.
- Added regression coverage for dependency failure, missing tool definition, and argument-binding failure terminal snapshots.
- Source and tests were read back from the target branch. Automated test execution is not verified; no passing CI claim is made.
