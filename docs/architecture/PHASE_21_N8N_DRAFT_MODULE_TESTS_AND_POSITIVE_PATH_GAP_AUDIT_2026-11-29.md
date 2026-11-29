# Phase 21 — n8n Draft Module Tests and Positive-Path Gap Audit
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope and safety
Read-only inspection of the live n8n draft workflows plus isolated n8n test executions using pinned synthetic data. No workflow was activated/published, no external business workflow was invoked, no credentials or secret values were read, and no Supabase, Cloudflare, or production resource was changed. Tests ran against inactive draft workflows and used code-node logic only; the Tool Execution Gateway test intentionally exercised its reject branch.

## Current live n8n state
- A complete current inventory returned exactly 102 workflows: 0 active and 102 inactive. All 102 were checked in one search result page; no active production workflow was found at this snapshot.
- DANG — Central Execution Agent (M7cQ53bNKkUCEHto), DANG Central Agent WF-040 (031Gf0a1eA3gttHj), WF-041 through WF-048, and DANG — Tool Execution Gateway (WdeE1qxaue8yoHeR) are all inactive and not published at inspection time.
- The central agent has 9 nodes and includes a webhook Header Auth trigger, envelope normalization, Cloudflare /v1/gateway/verify call, verification response binding, a verified gate, and a reject branch.
- The tool gateway has a Header Auth webhook, strict contract validator, trusted-contract gate, registered child-workflow call, evidence normalizer, and reject branch.
- The instance context reports 16 manual executions of the central agent as successful. This is workflow-engine status only; it is not evidence that business operations succeeded. Execution 129 is a forged-signature negative test and correctly returned HTTP 401 SIGNATURE_INVALID with businessOperationExecuted=false.

## Isolated draft tests executed
All test_workflow runs below returned n8n execution status success. The output assertions were inspected separately; status success means the test flow completed, including expected policy rejections.

| Workflow | Test execution(s) | Verified result |
|---|---:|---|
| WF-042 Tool Selector | 130, 137 | Selects enabled, approved tools only when tenant IDs match; cross-tenant registry row yields NO_APPROVED_TOOL. |
| WF-043 Tool Executor | 131, 138 | Valid preflight reaches BLOCKED_ADAPTER_NOT_CONFIGURED without invoking a side effect; cross-tenant approval fails closed with BLOCKED_FAIL_CLOSED. |
| WF-045 Approval Manager | 132, 139 | A matching approval by a distinct approver is accepted; self-approval remains PENDING and is rejected by separation-of-duties logic. |
| WF-044 Observation & Loop | 133, 140 | Same-tenant evidence can verify success; evidence for another tenant does not verify success. |
| WF-046 Job Queue Manager | 134 | Candidate discovery is tenant-scoped, but atomic claim remains blocked because no durable queue store is connected. |
| WF-047 Workflow Recovery | 135, 141 | A retry is eligible only with durable idempotency confirmation, no committed side effect, active lease, transient error and remaining retry budget; missing idempotency confirmation yields STOP_AND_ESCALATE. |
| WF-048 Task History | 136, 142 | Produces a sanitized tenant-scoped record; unverified context is rejected and no record is produced. |
| DANG — Tool Execution Gateway | 143 | Cross-tenant/unverified actor and registry markers are rejected; execution branch was not entered. |

## Confirmed positive-path limitations
1. WF-043 deliberately does not execute: its successful preflight output explicitly says the persistent idempotency store and concrete adapter are not connected. This is an expected fail-closed state, not a test failure.
2. WF-046 has no durable queue store or atomic claim implementation. Candidate selection is advisory only.
3. WF-048 prepares redacted records but does not append them to a persistent audit store.
4. WF-044 can evaluate supplied evidence but does not itself produce or persist execution evidence.
5. WF-045 validates a supplied decision but has no demonstrated connection to the existing Supabase approval persistence/API. A human approval must not be accepted merely because a caller submits an approvalDecision object.
6. The WF-040 Risk & Approval Gate creates an approvalRequest with a risk category but does not calculate the required actionHash or obtain a persisted approval decision. High-risk requests therefore remain pending unless a separately trusted approval contract is supplied.
7. WF-040 Select Authorized Tools reads runtime.toolRegistry, while WF-042 reads toolRegistry or runtime.toolRegistry. No verified Supabase registry-fetch node is present in the inspected WF-040 graph, and the WF-040 selector's eligible list is not explicitly mapped into WF-042's expected registry input. The live request path therefore has no demonstrated trusted registry hydration path.
8. WF-040's final report checks for execution.status === BLOCKED_FAIL_CLOSED, but WF-043 can return BLOCKED_ADAPTER_NOT_CONFIGURED after a valid preflight. This status is currently reported as PLAN_ONLY_NO_EXECUTION rather than a precise adapter-blocked status. It is not an authorization bypass, but it weakens operational reporting.
9. The central Cloudflare verification path and FastAPI direct n8n tool-execution path are distinct trust paths. FastAPI's N8nAdapter sends X-DANG-Gateway-Key with a canonical dispatcher payload; it does not send the Cloudflare gatewayProof. The central-agent webhook separately verifies gatewayProof through Cloudflare. Do not combine these paths or infer one proves the other.
10. No positive authenticated request from a real Supabase JWT through Cloudflare to the central agent and then to a verified business-tool result has been demonstrated. The forged-proof negative path is demonstrated; positive end-to-end remains a release gate.

## Recommended safe completion sequence
1. Keep all n8n workflows inactive while correcting contracts.
2. Define one explicit trusted registry input contract for WF-040/WF-042 and bind it to a server-side Supabase registry lookup, not client-supplied toolRegistry data.
3. Connect WF-045 to the existing durable approval API/store using tenant, requester, action fingerprint, approver, expiry, and separation-of-duties checks.
4. Map WF-043's BLOCKED_ADAPTER_NOT_CONFIGURED distinctly in WF-040 reporting.
5. Connect WF-046 and WF-048 to existing durable queue/audit persistence only after confirming existing tables and RPC contracts; do not create duplicate stores.
6. Preserve FastAPI's existing dispatcher, execution persistence, idempotency, and n8n adapter. Define and document the separate Cloudflare central-agent trust path.
7. Test a valid Supabase JWT and HMAC proof in an isolated environment, then test one non-destructive registered tool whose output is independently verified. Do not activate workflows until explicit release approval.

## Evidence limits
These are live draft inspections and isolated pinned-data tests. They do not prove that workflows are published, that a real approval was persisted, that a real tool executed, that queue/audit persistence is live, or that a positive authenticated end-to-end request works. No production readiness claim is made.