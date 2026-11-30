# Phase 165 — Approval-gated durable resume boundary

Date: 2026-11-30
Branch: `feature/backend-architecture-alignment`

## Verified approval path

The tracked approval flow already has a separate authorization boundary:

- `decide_approval_request` derives the approver from `auth.uid()`, requires owner/admin/manager organization role, rejects self-approval, and only decides pending, unexpired approvals.
- `approval_execution_payloads` stores the exact tool ID, tool version, arguments, and idempotency key in a service-role-only table.
- `get_approved_approval_execution_snapshot` returns that payload only when organization, approval ID, requester, tool key/version, payload fingerprint, approved status, expiry, and distinct approver all match.
- `ToolDispatcher` recomputes the payload fingerprint and requires the returned approved execution snapshot to equal the exact current tool request before it dispatches the tool.
- The generic durable `resume_agent_run` deliberately accepts only `waiting_for_user` and `paused`; it cannot bypass `waiting_for_approval`.

## Integration gap

The current AgentCore returns `awaiting_approval` and a Harness snapshot, but the foreground AgentCore path does not yet persist a durable run/checkpoint or an approval ID into the checkpoint envelope. The approval request is linked to the original request ID, and the dispatcher returns the approval ID as a tool result, but that is not yet a durable, versioned plan-resume record.

The existing `AgentResumeEnvelope` refuses approval-gated steps until the approval gate is satisfied, but it remains a source-level serialization contract and is not yet embedded in the Harness checkpoint by AgentCore.

## Required contract before approval resume is wired

1. Persist the exact plan envelope and pending step ID with the run checkpoint.
2. Persist the approval ID and bind it to tenant, original actor, request ID, pending step, tool key/version, and payload fingerprint.
3. On resume, require an approved, unexpired approval whose approver is distinct from the requester and currently authorized by the approval decision RPC.
4. Fetch the service-only approved execution snapshot and compare it with the checkpoint's exact pending tool request.
5. Acquire a fresh run fencing token and transition the run/checkpoint atomically only after all approval checks pass.
6. Execute the approved step using its original idempotency key; do not regenerate arguments or replay previously succeeded steps.
7. Append an audit event linking the approval ID, run ID, pending step, approver, and resumed worker.

## Release decision

Do not add an approval-specific resume RPC or wire AgentCore until the checkpoint/plan envelope is persisted and the full disposable PostgreSQL migration chain passes. The generic resume path remains intentionally unable to resume approval waits.

No production database, migration ledger, data, worker, deployment, or external integration was changed for this phase.
