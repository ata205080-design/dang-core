# Phase 59 — Recovery Concurrency and Approval Continuation Audit

Date: 2026-11-29
Branch: `integration/dang-backend-safe-consolidation-2026-11-29`
Status: source audit completed; one targeted source hardening prepared. No deployment.

## 1. Recovery concurrency findings

The existing recovery design has several sound protections:

- Candidate discovery is read-only and tenant-scoped.
- `claim_agent_run` locks the parent `agent_runs` row before acquiring/updating the unique `agent_run_leases` row. Concurrent workers for the same run serialize at the parent row; a second active claim receives `busy`.
- Recovery actions are only performed after a successful claim.
- Run lease renewal is fenced by organization, run, worker, lease token, and unexpired lease.
- Run-step writes are checked by the active-lease trigger.
- Batch concurrency is bounded; overlapping batches may rediscover a run, but the atomic claim is the final ownership gate.
- No automatic replay is performed for ambiguous external executions.

No separate double-claim/recovery-dispatch defect was established by this static review.

## 2. Targeted hardening: validate the heartbeat identity response

The recovery worker previously treated any renewal response with outcome `acquired` as proof that its lease remained valid. It did not compare the returned run ID, worker ID, and fencing token with the values originally claimed.

The worker now fails closed if any of these values differ, cancels the local recovery operation, and reports `lease_unconfirmed`. Regression cases were added for mismatched worker, token, and run identity.

Files:
- `apps/api/src/dang/tools/recovery_worker.py`
- `tests/test_recovery_worker_heartbeat.py`

This is a response-integrity check; the database fencing trigger and RPC remain the authority.

## 3. Approval continuation: confirmed integration gap

The approval creation and decision components exist, and the dispatcher already validates an approved record against:
- organization;
- original request ID;
- requester;
- approver distinct from requester;
- payload fingerprint;
- tool ID and version;
- expiry.

The approved execution snapshot is also retrieved using tenant, approval ID, requester, tool, version, fingerprint, approved status, expiry, and approver checks.

However, the end-to-end Agent API continuation is incomplete:

1. `AgentCore` constructs `ToolExecutionRequest` without setting its optional `approval_id`.
2. When dispatch returns `AWAITING_APPROVAL`, `AgentCore` returns the run state but does not expose a dedicated approval continuation contract.
3. `POST /v1/agent/run` returns the request ID, but does not return the approval ID from the tool result.
4. The approvals router exposes inbox and decision endpoints, but no endpoint that resumes the exact approved execution snapshot.

Therefore the existing lower-level dispatcher capability must not be mistaken for a complete user-facing approval continuation flow.

## 4. Safe continuation design required before implementation

Implement a dedicated authenticated continuation operation, not a blind re-plan of the original natural-language request.

The continuation must:
- authenticate the current caller and resolve their current organization membership;
- load the approved request under the same organization;
- require the caller to be the original requester (the approver remains a distinct actor);
- load the immutable stored execution snapshot using the approved-snapshot RPC;
- verify the stored tool/version still resolves to an enabled tool and the current caller remains authorized;
- execute only the stored arguments and stored idempotency key, never model-generated replacements;
- reserve/complete through the existing durable idempotency mechanism;
- reject changed arguments, tool version, tenant, requester, expired approval, or missing snapshot;
- return the existing execution status and workflow execution reference without leaking the private snapshot.

Before adding the endpoint, inspect the existing identity dependency, AgentCore/dispatcher construction in `app.py`, and tool registry wiring so the implementation reuses established auth and dependencies. Do not introduce a second authorization or execution path.

## 5. Safety / verification

- No Supabase migration was applied.
- No n8n workflow was activated or modified.
- No scheduler, recovery batch, Cloudflare, Neon, secret, or production setting was changed.
- No PR was merged and no deployment was performed.
- GitHub CI and local test execution are not evidenced by this audit.
- The seven canonical baseline migrations remain missing; the migration chain is not safe to replay against the canonical database yet.

## Next phase

Phase 60 should design and implement the dedicated approved-snapshot continuation path with regression tests for requester/tenant/tool binding, immutable snapshot use, expiry, approval reuse, and idempotent replay. The API contract must be settled before writing the endpoint.
