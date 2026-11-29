# Phase 35 — Approval Decision-to-Execution Continuation Gap Audit
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope and safety
Read-only review of `AgentRunBody`, `/v1/agent/run`, `AgentCore.handle`, `ToolExecutionRequest`, dispatcher approval validation, approval API routes, and approval persistence methods.

No code, SQL, database, CI, n8n, Cloudflare, or production configuration changed. No tests were executed.

## 1. Approval request creation and decision exist
The dispatcher can create a durable approval request and encrypted/private execution snapshot through Supabase persistence. The approval API exposes:
- GET `/v1/approvals` to list pending approvals.
- POST `/v1/approvals/{approval_id}/decision` to approve or reject.

The decision endpoint persists a decision through `decide_approval_request`. This confirms the approval inbox and decision write path exist in source.

## 2. No approval-to-run continuation path is wired
The decision endpoint returns the decision result but does not enqueue, claim, or resume the associated Agent Run.

The active AgentRunBody accepts organization, message, language, conversation_id, and request_id; it has no approval continuation contract. AgentCore constructs ToolExecutionRequest without an approval_id. The active API route does not load the approved execution snapshot and does not call a resume operation.

The dispatcher only uses an approval when an approval_id is explicitly supplied in ToolExecutionRequest. AgentCore's current construction path does not supply one. Therefore the existing approval decision API does not by itself resume the waiting tool execution.

## 3. Re-planning is not a safe substitute
Calling `/v1/agent/run` again with the same request_id re-enters planning. Planner generates a new plan_id, and AgentCore does not load a stored immutable plan. A fresh plan can differ in step order, tool choice, arguments, or step identity. It must not be treated as the approved execution.

The approved private snapshot already binds tool ID, version, arguments, and idempotency key. A safe continuation must execute exactly that snapshot after revalidating:
- authenticated tenant and requester
- approval ID, approved status, expiry and distinct approver
- tool ID and version still enabled and allowed
- payload fingerprint and idempotency key
- current policy/guardrails and active run lease
- persisted plan/run identity and step position

## 4. Required continuation contract
A dedicated server-side continuation operation should:
1. Accept an approval ID and authenticated access token, not model-supplied tool arguments.
2. Resolve approval under the authenticated organization and requester scope.
3. Retrieve the approved private execution snapshot from Supabase.
4. Resolve the durable run and exact paused step from persisted run metadata/step state.
5. Claim the run with a fencing token.
6. Revalidate current tool registry/version/permissions and approval binding.
7. Dispatch only the immutable approved snapshot using the existing idempotency key.
8. Persist the external execution reference and resulting step state under the active run lease.
9. Resume only subsequent steps from the same immutable plan.
10. Close the parent run terminal state when all required steps finish.

If the parent run/plan/step cannot be resolved unambiguously, fail closed and require a new explicit user request; do not silently create a new plan under an old approval.

## 5. Preserve existing controls
Do not bypass `ToolDispatcher`, durable approval storage, idempotency reservation, tool registry, GuardrailEngine, or tenant authorization. The continuation endpoint must not accept raw arguments from the client or use an approval ID as sufficient authorization on its own.

## 6. Tests required before enabling continuation
- approved request resumes the same stored tool snapshot and same run/step
- rejected/expired/cancelled approval cannot dispatch
- requester cannot self-approve
- different tenant/user cannot load or resume approval
- tool disabled or version changed after approval fails closed
- changed payload fingerprint fails closed
- duplicate continuation requests replay/in-progress safely
- lease loss fences the old continuation worker
- crash after approval decision but before dispatch can resume safely
- crash after external acceptance observes the original execution rather than blindly dispatching again
- run reaches terminal state and disappears from recovery candidates

## Evidence boundary
This is a source-level wiring audit. It does not assert that no out-of-band manual process exists. It confirms the inspected active API and AgentCore source does not implement the approval continuation path.
