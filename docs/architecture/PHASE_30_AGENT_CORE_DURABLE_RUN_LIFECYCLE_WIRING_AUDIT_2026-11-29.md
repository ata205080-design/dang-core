# Phase 30 — Agent Core Durable Run Lifecycle Wiring Audit
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope and safety
Read-only inspection of the active API route, AgentCore, runtime factory, ToolDispatcher, and SupabaseExecutionPersistence. Documentation-only phase. No application source, SQL, database, workflow, CI, deployment, or production configuration was changed. No tests were executed.

## 1. Active /v1/agent/run path
The FastAPI route authenticates the bearer token and active organization membership through SupabaseIdentityProvider, constructs TrustedExecutionContext, and calls AgentCore.handle.
The route does not create or claim a durable agent run before invoking AgentCore.

## 2. AgentCore lifecycle behavior
AgentCore:
- loads tenant-scoped available tools;
- derives effective tool permissions from authenticated role and each tool's allowed_roles;
- runs planning and GuardrailEngine;
- dispatches plan steps sequentially;
- stops on approval, accepted/in-progress, or failure;
- generates a final response.

In the inspected AgentCore source, it does not call SupabaseExecutionPersistence.claim_run, renew_run_lease, release_run_lease, record_run_step, or get_run_resume_state. It does not persist a durable run lifecycle around the plan.

## 3. What is already wired
The runtime factory constructs SupabaseExecutionPersistence and injects it into ToolDispatcher. The dispatcher uses it for:
- approval lookup and creation;
- approval execution snapshot retrieval;
- atomic idempotency reservation;
- terminal idempotency completion with fencing token.

The runtime factory also constructs N8nAdapter and SupabaseToolRegistry. The in-memory IdempotencyStore argument is fallback-only in the dispatcher when durable persistence is absent; the production runtime supplies durable persistence.

## 4. Architectural gap
Durable tool-call idempotency is wired, but durable Agent-run lifecycle is not wired into the synchronous AgentCore path. Run leases, run-step snapshots, resume-state reads, and recovery-candidate discovery exist as persistence/recovery primitives, but the active AgentCore route does not orchestrate them.
Therefore, the presence of run lease and run-step SQL migrations does not prove that an interrupted /v1/agent/run can be resumed end-to-end. Current behavior may prevent duplicate individual tool effects while still lacking complete plan/step continuation semantics.

## 5. Required composition design before code changes
Do not simply add run-lease calls around the current route. First define:
1. Which layer creates the durable agent_runs row and its stable request/plan identity.
2. Whether the API request remains synchronous while a separate worker owns continuation, or whether AgentCore claims and renews a lease inline.
3. How every plan step is recorded before/after external execution, including approval wait, accepted n8n execution, terminal result, and unknown external outcome.
4. How n8n execution observation maps to a persisted step and effect verifier before retry.
5. How replay of a request returns the existing run state rather than creating a second plan or side effect.
6. How conversation message persistence and run idempotency share request identity without conflating conversation and business-operation keys.

## 6. Required tests
- crash before first tool dispatch;
- crash after reservation but before n8n request;
- timeout after n8n accepts but before response reaches FastAPI;
- crash after side effect but before idempotency completion;
- lease expiry and stale worker fencing;
- resume after approval;
- multiple plan steps with dependency bindings;
- tenant isolation for run, step, and recovery candidate;
- duplicate /v1/agent/run request with same and different request IDs.

## 7. Gate
Do not wire run leases into AgentCore until the composition boundary and unknown-outcome policy are approved and the complete migration chain passes in disposable PostgreSQL. Preserve current durable tool idempotency and recovery components. Do not activate n8n or modify canonical Supabase as part of this audit.

## Evidence limits
This is a source-level wiring audit. It does not claim that recovery is broken in every path, nor that the current code has passed end-to-end crash-recovery tests. No runtime tests or live database changes were performed.
