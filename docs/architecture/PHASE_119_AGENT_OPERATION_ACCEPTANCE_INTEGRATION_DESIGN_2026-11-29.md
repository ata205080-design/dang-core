# Phase 119 — Agent Operation Acceptance and Runtime Integration Design

Date: 2026-11-29
Branch: `feature/operation-ledger-outbox`
Status: Design only; no runtime wiring or activation

## Purpose

Define the safe integration boundary between AgentCore, ToolDispatcher, the transactional operation ledger/outbox, and the existing external integration provider executor without bypassing tenant authorization, tool policy, approvals, or durable run semantics.

## Read-only audit findings

1. `AgentCore.handle` plans a sequence of steps, resolves bindings from prior successful step results, calls `ToolDispatcher.dispatch` synchronously, and synthesizes a final response only after all steps finish.
2. `ToolDispatcher.dispatch` currently performs tenant-scoped tool lookup, policy authorization, tool-version and JSON-schema checks, approval validation, durable idempotency reservation, executor invocation, output validation, and durable completion.
3. `build_agent_core_runtime` constructs the synchronous dispatcher with `SupabaseExecutionPersistence` and `external integration providerAdapter`. It does not construct an operation ledger or outbox worker.
4. `create_app` does not schedule or expose the operation worker.
5. `SupabaseIdentityProvider.authenticate` resolves the current active membership and role using the user's access token. A background worker has no user access token and must not trust role or permissions from an operation payload.
6. Existing source includes `agent_run_steps` persistence, run lease claim/renew/release, and resume-state retrieval. However, the inspected runtime does not currently create a durable run or persist a complete immutable execution plan before dispatch.
7. The operation ledger adapter and migration provide acceptance, outbox claim, operation claim, lease renewal, completion, reconciliation, and unknown-outcome resolution. The migration remains source-only and has not been applied.
8. The repository's migration baseline has unresolved historical-source recovery requirements. No schema inference or database mutation is permitted to work around that blocker.

## Required integration contract

### API acceptance boundary

Before an operation is accepted, the API path must:

- derive organization, actor, and role from authenticated identity and current active membership;
- load the current tenant-scoped tool definition and workflow registration;
- enforce enabled state, role policy, tool version, input schema, and current guardrail decision;
- compute a canonical fingerprint bound to organization, actor, operation type, tool identity/version, arguments, and execution/run identity;
- require a valid approval for high/critical or approval-required actions; if approval is absent, create/return the existing approval request and do not enqueue execution;
- store an immutable, versioned execution snapshot in the operation payload, excluding secrets and excluding any caller-supplied role/permission claims;
- atomically accept the operation and create its outbox event through the ledger RPC.

The acceptance response must distinguish accepted, replayed, and conflicting requests and expose the operation identifier needed for status retrieval.

### Worker execution boundary

For each claimed operation, the worker must:

- use the relational operation/outbox columns as authoritative for operation ID, organization ID, actor ID, and operation type;
- validate the versioned payload schema and reject unknown operation types;
- re-resolve the actor's current active organization membership and role from a trusted server-side source before execution;
- reload the tenant-scoped tool and workflow registration and revalidate enabled state, role, version, schema, and policy;
- re-read approval state and validate approver/requester separation, organization, request, tool/version, fingerprint, and expiry immediately before execution;
- invoke the existing dispatcher/executor path rather than calling external integration provider directly;
- map ambiguous external execution failures to `unknown_outcome`, never to a blind retry;
- persist the outcome using the operation lease token and generation, and acknowledge/retry the outbox event only according to the fenced ledger result.

Payload-provided role, permissions, workflow IDs, or approval status are never authoritative.

### Durable AgentCore continuation

The current synchronous AgentCore depends on completed prior-step results for bindings. Returning `in_progress` after accepting one step is not sufficient to resume a multi-step plan.

Before enabling asynchronous multi-step execution, a durable run contract must exist that:

- creates a tenant-scoped run before accepting its first operation;
- persists the immutable plan and ordered step definitions, including dependency/binding metadata;
- persists each step's input snapshot, operation ID, idempotency key, status, and verified output;
- claims and renews the run lease when a continuation worker advances the plan;
- resumes only from contiguous, verified successful steps;
- pauses safely for approvals and resumes only after fresh approval validation;
- prevents later dependent steps from running when a prerequisite is failed, rejected, or unknown;
- provides an authenticated status/result endpoint for the mobile client.

The existing run-step and run-lease primitives may be reused only after the actual canonical run schema and creation contract are verified. Do not assume a plan ID is already a persisted run ID.

## Safe implementation sequence

1. Add a trusted service-side active-membership resolver for worker execution, with focused tests.
2. Add a typed operation execution handler that validates the immutable payload, rebuilds a trusted context from ledger identity plus current membership, and calls the existing dispatcher.
3. Add dispatcher acceptance logic that preserves all existing validation and approval gates before calling the operation ledger.
4. Define and test the durable run/plan snapshot contract using verified existing schema; recover missing canonical migration sources before any schema change.
5. Add authenticated operation/run status retrieval and AgentCore response mapping.
6. Wire the worker as an explicitly disabled, injectable runtime component; do not start a scheduler by default.
7. Add failure, replay, tenant-isolation, role-change, tool-disable/version-change, approval-revocation/expiry, lease-loss, and multi-step-resume regression tests.
8. Enable only after local/CI tests and staging database verification succeed, with separate explicit deployment approval.

## Current gate

- This document records a source audit and integration design only.
- No application source files were changed in this phase.
- No tests were executed or claimed as passing.
- No migration was applied and no Supabase data/schema was changed.
- No external integration provider workflow, worker, scheduler, webhook, billing path, or Cloudflare setting was activated or modified.
- No merge or deployment was performed.

The outbox remains non-production and must stay disabled until all acceptance, identity, approval, durable-run, and verification gates are satisfied.
