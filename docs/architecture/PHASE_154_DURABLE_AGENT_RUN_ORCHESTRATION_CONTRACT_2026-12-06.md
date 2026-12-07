# Phase 154 — Durable Agent Run Orchestration Contract

Date: 2026-12-06
Branch: `feat/agent-harness-completion`
Base: `feature/operation-ledger-outbox`
Status: **BLOCKED — contract specification only; no runtime or database activation**

## Purpose

Define the smallest safe integration boundary needed to make the existing AgentCore/Harness restart-safe. This phase must extend the current implementation; it must not replace AgentCore, Planner, Guardrails, RAG, ToolDispatcher, operation ledger/outbox, execution persistence, recovery worker, or resume contract.

## Verified existing pieces

The current branch already contains:

- In-process Harness state, versioned transitions, loop limits, usage accounting, checkpoint encoding/restoration and user-decision validation.
- `SupabaseExecutionPersistence` methods for run lease claim/renew/release, append-only step persistence, and resume-state reads.
- Recovery candidate listing, tenant-scoped lease acquisition, lease fencing, provider-neutral external execution observation, business-effect verification, and safe deferral/manual-review outcomes.
- A recovery batch factory that is explicitly invoked and does not start a scheduler.
- A recovery coordinator that is read-only and does not dispatch or retry external actions.
- Metadata-only Harness events and the existing logical tool boundary.

## Confirmed integration gaps

1. **No production create-or-get run contract.** The current execution persistence adapter has no actor-bound request-fingerprint/create-or-get method for `agent_runs`.
2. **Foreground path is not durable.** `AgentCore.handle` creates a new in-memory `HarnessSnapshot` using the request ID. It does not create/load a durable run row or acquire a run lease before planning and execution.
3. **Checkpoint writes are not wired into foreground transitions.** The existing append-only step persistence method is not invoked for every Harness checkpoint/state transition in the foreground path.
4. **Recovery is not a Harness resume engine.** The current recovery coordinator can inspect persisted run steps and verify external effects, but it does not restore the validated Harness checkpoint, reconstruct the complete execution plan, revalidate current Guardrails/tool definitions, and resume the exact next step.
5. **No end-to-end crash-boundary proof.** Existing unit/SQL tests cover individual persistence and recovery behaviors, not a foreground run interrupted and resumed through the same durable run identity.

## Database prerequisites — do not guess

Before implementing the production adapter, recover and verify the authoritative schema/migrations for the seven applied baseline files:

- `20261116100312_dang_initial_private_schema.sql`
- `20261116100324_dang_security_and_fk_index_hardening.sql`
- `20261116185828_dang_auto_create_profile_on_signup.sql`
- `20261126150525_dang_multitenant_core_v1.sql`
- `20261126150631_dang_rls_hardening_and_fk_delete_scope.sql`
- `20261126150925_dang_rls_tenant_scoping_and_rag_v1.sql`
- `20261126151030_dang_rls_policy_performance_and_fk_indexes.sql`

Do not infer DDL from the current catalog, draft baseline package, legacy `dang.*` SQL archives, or the differently identified project reference in the current manifest. Do not generate replacement historical migrations or apply DDL to the primary Supabase project.

## Required implementation order after schema provenance is resolved

1. **Contract discovery:** verify exact `agent_runs` and run-step columns, constraints, RLS, function owners/grants, and current RPC signatures from authoritative migration sources plus disposable PostgreSQL/Supabase-compatible tests.
2. **Create-or-get RPC:** define an atomic, tenant- and actor-bound request fingerprint contract. Same actor + same request fingerprint must return the same run; same key with a different fingerprint must conflict. Cross-tenant and cross-actor behavior must be explicit and tested.
3. **Foreground lease:** acquire a fenced lease before mutable execution. Every checkpoint/step write and terminal transition must validate organization, run, worker, lease token, and expected version. Lease loss must stop further side effects.
4. **Checkpoint integration:** persist a versioned, bounded, allowlisted checkpoint before crossing each crash boundary. Never persist credentials, raw access tokens, or unfiltered sensitive tool output.
5. **Harness-aware recovery:** load the exact checkpoint and plan, validate schema/version and tenant/actor scope, re-check current tool definitions and Guardrails, inspect any in-flight external operation, and continue only from a proven safe boundary. Ambiguous side effects remain `UNKNOWN_OUTCOME` or manual review; never blindly replay.
6. **Foreground/recovery race tests:** run two claimants concurrently; prove one lease wins; prove stale lease tokens cannot write; prove expired lease recovery; prove a crash before dispatch, during dispatch, after external success but before checkpoint, and after checkpoint each has a deterministic safe outcome.
7. **Disposable integration gate:** fresh install, migration replay, RLS/privilege tests, actor/tenant isolation, concurrency, restart recovery, and repeat execution must all pass before any production enablement.

## Acceptance criteria

- One logical request creates or retrieves exactly one durable run under the documented actor/tenant/fingerprint rules.
- A run cannot be advanced by a caller from another tenant or an unauthorized actor.
- A worker without the current lease token cannot mutate run state or dispatch the next side effect.
- Every persisted checkpoint is versioned, bounded, validated, and sufficient to reconstruct the exact next safe action.
- Recovery revalidates current authorization and tool contracts; it never trusts stale planner output as current authorization.
- External side effects are never retried solely because the worker timed out or crashed.
- Crash/restart integration tests prove all owned boundaries on a disposable database.
- Production remains disabled until migration provenance, target identity, and release approvals are independently verified.

## Explicit non-goals

- No migration generation or replay in this documentation phase.
- No production database access, schema changes, deployment, merge, secret changes, worker activation, or scheduler activation.
- No replacement of existing modules and no claim that the current logical tool boundary is an OS/container sandbox.

## Current decision

Phase 154 is specified but blocked on authoritative database provenance. The existing recovery and persistence components are valuable foundations, but they do not yet constitute an end-to-end durable Agent Harness lifecycle.



## Implementation status update — 2026-12-07

The database-baseline provenance blocker described above has been superseded by the Phase 155 reconstruction update: all seven DANG baseline source migrations now exist as schema-derived clean-install reconstructions and pass disposable PostgreSQL replay. They are not represented as the original historical byte streams.

Two of the previously missing durable-run persistence prerequisites are now implemented and CI-verified:
- Phase 156: actor-bound, versioned SHA-256 request fingerprint and atomic `create_or_get_agent_run` RPC.
- Phase 157: lease-fenced `finish_agent_run` RPC that persists terminal state and expires the exact lease in one transaction.

Still not implemented in the foreground AgentCore lifecycle: canonical request fingerprint integration before RAG/planning, run claim/renew orchestration, step-intent/result persistence around every tool side effect, checkpoint save/load wiring, terminal RPC invocation, and Harness-aware recovery/resume. The overall Phase 154 contract therefore remains partially implemented, not complete.
