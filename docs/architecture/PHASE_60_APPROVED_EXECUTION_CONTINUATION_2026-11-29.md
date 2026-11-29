# Phase 60 — Approved Execution Continuation

Date: 2026-11-29  
Branch: `integration/dang-backend-safe-consolidation-2026-11-29`  
Status: source implementation and regression tests added; tests and live integration not yet executed.

## Objective

Complete the missing requester-facing continuation path for an already-approved high-risk tool operation without replanning the natural-language request or accepting replacement arguments from the client/model.

## Implementation

1. `ToolDispatcher.resume_approved` loads the approval under the authenticated organization and validates approved state, expiry, original requester, distinct approver, stored fingerprint, tool key, and version.
2. It resolves the currently enabled tenant tool and rejects a missing tool or version drift.
3. It retrieves the approved execution snapshot using the organization, approval ID, original requester, tool/version, and stored fingerprint.
4. It accepts only the exact snapshot contract: tool ID, tool version, arguments, and the original idempotency key. It never accepts execution arguments from the continuation request.
5. It constructs the existing `ToolExecutionRequest` with the original approval ID and calls the existing dispatcher. Current role/permission checks, schema validation, idempotency reservation, lease fencing, executor timeout, and persistence remain in the existing dispatch path.
6. The dispatch context uses the original request ID stored in the approval record. The authenticated user and organization always come from the current identity provider result.
7. `AgentCore.resume_approved` exposes the dispatcher operation without invoking the planner, RAG, responder, or model.
8. `POST /v1/approvals/{approval_id}/continue` requires a bearer token and organization ID, revalidates active membership, and returns only execution status/reference metadata. It does not expose the private snapshot.
9. The original `POST /v1/agent/run` response now includes `approval_id` when a tool is awaiting approval.

## Regression coverage added

- API continuation rejects a caller without active organization membership before invoking Agent Core.
- API continuation passes the authenticated identity and requested approval ID to Agent Core.
- Agent-run API regression test verifies that the pending approval ID is returned to the requester.
- Dispatcher continuation rejects a different requester before reading the private snapshot.
- Dispatcher continuation rejects expired approvals before reading the private snapshot.
- Positive-path dispatcher test verifies the exact approved arguments, original request ID, approval ID, and idempotency key reach the existing executor/persistence path once.
- Malformed snapshot and current tool-version drift are rejected before execution.
- The snapshot's business arguments are re-hashed against the approval fingerprint before dispatch; tampered arguments and invalid idempotency keys are rejected before reservation or execution.
- Current role authorization is rechecked; a role that is no longer allowed cannot reserve or execute the operation.

## Safety boundaries

- No migration, database write, Supabase configuration change, n8n workflow change, Cloudflare/Neon change, scheduler activation, secret change, deployment, or merge was performed.
- No new execution engine or alternate authorization path was introduced.
- The current registry version and current tool authorization remain required at continuation time.
- The original stored idempotency key is reused to prevent a second business operation on repeated continuation attempts.

## Verification still required

- Run the new tests and the complete Python suite in CI.
- Execute the expanded positive-path and rejection tests; they are authored but not yet run.
- Run end-to-end approval continuation against a disposable database with a mocked or controlled executor.
- Verify the deployed database's approved-snapshot RPC contract matches the adapter and that the seven missing baseline migration sources have been recovered before considering migration reproducibility complete.
- Verify the approval inbox/decision/continuation lifecycle with two distinct test users (requester and approver) in a disposable organization.

Do not treat this phase as production-ready until those gates are evidenced.
