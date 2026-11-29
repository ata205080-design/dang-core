# Phase 10 — Existing FastAPI Approval System vs n8n Approval Draft
Date: 2026-11-29
Scope: Read-only reconciliation of existing FastAPI approval persistence/dispatcher contracts against n8n WF-045.
Safety: No backend code, database, workflow, or production setting was changed in this phase.

## Existing FastAPI approval capability (verified in source)
The existing backend already has an approval contract:
- `ApprovalRecord` binds approval ID, organization ID, request ID, requester ID, approver ID, payload fingerprint, tool ID, tool version, approved state and expiry.
- `validate_approval` requires approved state, timezone-aware non-expired timestamp, same organization/request/requester, a different approver, exact payload fingerprint, exact tool ID and exact tool version.
- `SupabaseExecutionPersistence.create_approval_request` calls the existing `create_approval_request` RPC and stores the execution snapshot.
- `get_approval_execution_snapshot` retrieves the approved immutable snapshot through `get_approved_approval_execution_snapshot`.
- Authenticated approval inbox and decision methods already exist: `list_pending_approval_requests` and `decide_approval_request`.
- `ToolDispatcher` creates a pending approval when a high-risk tool is missing a valid approval; after approval it rechecks the exact stored snapshot against tool/version/arguments/idempotency key before reserving execution.
- Existing dispatcher tests cover high-risk approval enforcement, request binding, different approver, and idempotency actor/payload binding.

## n8n WF-045 difference
WF-045 is a three-node draft with a Code node that validates a caller-supplied `approvalDecision`. It checks tenant/request/requester/action hash, distinct approver, timestamps and status, but the inspected workflow contains no persistent approval RPC, authenticated inbox lookup, decision retrieval, or immutable execution snapshot lookup.

WF-040 currently invokes WF-045 before the final tool selection. The risk gate sets a risk category but does not calculate the selected-tool payload fingerprint. This is incompatible with the backend approval model, where approval is created only after the dispatcher knows the exact tool, version, actor, tenant, arguments and idempotency key.

## Architectural conclusion
Do not build a second n8n approval ledger or trust a client-supplied approval object. The existing FastAPI + Supabase approval persistence is the canonical implementation to preserve.

Recommended responsibility boundary:
1. n8n may orchestrate planning and route a request to the backend.
2. FastAPI ToolDispatcher selects/validates the exact tenant-scoped tool and computes the canonical actor/tenant/tool/version/arguments fingerprint.
3. FastAPI creates the pending approval and immutable snapshot through the existing Supabase RPC.
4. The mobile app uses the existing authenticated approval inbox/decision APIs; approver identity must come from the authenticated session, not a request-body claim.
5. On resume, FastAPI re-fetches the approval and exact snapshot, validates separation of duties and expiry, then performs durable idempotency reservation before invoking the approved adapter.
6. n8n may receive sanitized approval state for orchestration/reporting, but it must not become an alternative source of truth.

## Required follow-up
- Map the existing FastAPI approval routes and their mobile callers.
- Decide whether WF-045 should become a thin read-only orchestration adapter to the backend, or be removed from the execution chain in a separate reviewed change. Do not remove it automatically.
- Reconcile the FastAPI → n8n service contract separately from the public Cloudflare → n8n proof contract.
- Preserve the existing SQL RPCs, approval snapshot, dispatcher fingerprint and RLS.
- Add an integration test that creates a pending approval, approves it as a different authenticated user, resumes with the exact same snapshot, and rejects altered tool/version/arguments/actor/idempotency values.

## Gate
| Requirement | Status |
|---|---|
| Backend durable approval record | Present in source |
| Tenant/request/requester binding | Present in backend validation |
| Distinct approver and expiry | Present in backend validation |
| Tool/version/argument fingerprint | Present in dispatcher |
| Immutable approved snapshot | Present in persistence and dispatcher |
| Authenticated approval inbox/decision methods | Present in persistence |
| n8n WF-045 durable source integration | Not present |
| Canonical ownership | FastAPI + Supabase should remain authoritative |
| Positive mobile → approval → resume E2E | Not verified |

## Outcome
The existing backend approval system is more complete and more strongly bound than the n8n WF-045 draft. Preserve it as the single source of truth. Do not weaken the backend dispatcher or introduce a parallel n8n approval store.


## API surface and client integration evidence
The backend exposes the approval API in `apps/api/src/dang/tools/approval_api.py`:
- `GET /v1/approvals?limit=&offset=` forwards the caller's Supabase access token to the pending-approval inbox RPC.
- `POST /v1/approvals/{approval_id}/decision` accepts only `approved` or `rejected` plus an optional bounded reason, and forwards the same user token to the decision RPC.
- The API maps Supabase 401/403/404/409 responses to explicit HTTP errors; no organization ID or approver ID is accepted in the request body.
- `tests/test_approval_api.py` verifies bearer-token forwarding, pagination, unauthenticated rejection, and page-size validation. `docs/api/approval-endpoint.md` documents that PostgreSQL derives the approver from `auth.uid()`, checks active owner/admin/manager membership, prevents self-approval, locks the row, and only transitions pending unexpired requests.
- `tests/test_tool_dispatcher_approval_creation.py` verifies that the dispatcher persists a pending approval and does not invoke the executor before approval.

The inspected repository tree contains no Android/mobile client source path for approval inbox or decision UI, so mobile consumption is not proven here. The documented mobile-facing contract is sufficient to implement against, but the actual DANG app repository/caller must be located and inspected before claiming the UI is connected.
