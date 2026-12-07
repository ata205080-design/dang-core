# Phase 153 — Agent Harness Runtime Completion

Date: 2026-12-06
Branch: `feat/agent-harness-completion`
Base: `feature/operation-ledger-outbox`

## Objective

Complete the missing runtime boundaries around the existing Phase 139–143 Harness lifecycle, loop controller, usage metering, user decision contract and append-only checkpoint adapter. Existing AgentCore, Planner, Guardrails, RAG, ToolDispatcher, provider adapters, egress proxy, operation ledger/outbox and external integration provider integrations remain in place.

## Added runtime components

- **Tool execution boundary:** validates the trusted organization/actor/request/trace envelope, tool identifier, idempotency key and provider allowlist; caps serialized request and response sizes. It is a logical application boundary, not an OS/container sandbox and does not execute arbitrary code.
- **Error classification:** distinguishes validation, policy, safe pre-side-effect transient timeout, ambiguous post-side-effect timeout and internal failures. Ambiguous side effects are never marked retryable.
- **Metadata-only observability:** defines typed lifecycle events and a structured logging sink. Event payloads intentionally exclude prompts, tool arguments, credentials and tool results. Sink failure cannot interrupt agent execution.
- **Context management:** bounds knowledge and conversation context independently and as a combined budget; preserves the knowledge prefix and the most recent conversation tail.

## Integration

- ToolDispatcher validates each outbound execution envelope before calling the existing provider executor and validates response size before accepting the result.
- AgentCore can emit metadata-only Harness lifecycle events and applies a bounded context envelope before planner and responder calls.
- Runtime factory enables structured Harness event logging by default. Existing constructor callsites remain compatible through optional dependencies.

## Safety boundaries

- No arbitrary Python/shell/code execution is introduced.
- No new network route is introduced. Existing API/MCP/external integration provider adapters and egress policy remain authoritative.
- No automatic retry is added. An ambiguous external outcome remains quarantined under the existing idempotency/operation-ledger rules.
- No Supabase schema, migration, RPC, RLS policy, data, secret, credential, worker activation, or deployment is changed.
- No existing module is removed or replaced.

## Verification

- Added isolated unit tests for the new boundary, context budget, error classification and observer isolation.
- Full Python Quality, Ruff, PostgreSQL contract and Squid runtime jobs must pass on this branch before merge.
- No production readiness or real network-isolation claim is made by unit tests alone.


## Remaining production gate — durable run orchestration

The pre-existing Phase 143 blocker is intentionally not bypassed by this phase:

- The canonical `agent_runs` creation/status/request-ID contract is not established by the recovered baseline migration sources.
- The foreground API path does not yet create a durable run row and acquire/hold the corresponding run lease for the complete AgentCore lifecycle.
- The checkpoint adapter is not yet wired to every foreground state transition, and a production Harness-aware recovery handler does not yet reconstruct and resume the exact pending plan step.
- The seven authoritative baseline SQL files remain missing. No replacement schema or migration is safe to invent.

Therefore Phase 153 adds the missing in-process runtime boundaries but does **not** claim restart-safe end-to-end run recovery or full production Harness completion. Those require a separately reviewed database-contract recovery phase.


## Runtime hardening follow-up — 2026-12-06

A focused review of the original Harness integration found and corrected additional gaps without changing existing module ownership:

- Durable operation acceptance now passes the same trusted organization/actor envelope as direct dispatch and is rejected by the Harness sandbox before the operation ledger is written.
- Direct dispatch now validates the serialized execution envelope before reserving idempotency. An invalid or oversized request therefore cannot leave a false in-progress reservation.
- AgentCore moves into PLANNING before tool-catalog and RAG work, and records a metadata-only RUN_FAILED event when catalog lookup, knowledge retrieval, planning, or guardrail evaluation fails.
- AgentCore records FAILED for planning/responder failures and UNKNOWN_OUTCOME for a timeout escaping a direct side-effecting dispatch. Cancellation remains un-swallowed.
- Added regression tests for sandbox rejection before ledger acceptance, no idempotency reservation on sandbox rejection, planning failure lifecycle telemetry, and ambiguous dispatch timeout quarantine.
- Updated stale dispatcher test fixtures to calculate the currently enforced actor/provider-bound fingerprint rather than an obsolete fingerprint shape.

The latest CI run must complete before these changes can be called verified. The durable run lifecycle remains blocked by Phase 145: no production `agent_runs` create-or-get adapter, lease lifecycle integration, foreground checkpoint wiring, or Harness-aware recovery handler is enabled.


## Durable-run prerequisite update — 2026-12-07

The persistence foundations have advanced without changing existing module ownership: Phase 156 added actor-bound durable run acceptance and Phase 157 added atomic lease-fenced terminal completion. Both passed disposable CI verification. These changes do not yet alter `AgentCore.handle`; its run ID remains in-process and its checkpoints are not yet wired to durable storage. The production Harness completion gate remains open until the foreground lifecycle, safe step boundaries, and recovery resume path are integrated and crash-tested end to end.
