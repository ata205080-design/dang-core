# Phase 09 — High-Risk Approval and Tool-Selection Gate Audit
Date: 2026-11-29
Scope: Read-only review of the current live draft logic in WF-040, WF-042, WF-043 and WF-045.
Safety: No workflow was executed, activated, published, or changed in this phase.

## Finding
The current WF-040 order cannot complete a high-risk action with a verifiable approval binding:
1. WF-040 Risk & Approval Gate classifies the request and sets `approvalRequest.riskCategory`, but does not calculate or set `approvalRequest.actionHash`.
2. WF-040 invokes WF-041, then WF-045 Approval Manager, before the authorized tool selection and WF-042 Tool Selector stages.
3. WF-045 requires the decision's `actionHash` to equal `approvalRequest.actionHash`; it also requires a distinct approver and valid decision/expiry timestamps.
4. WF-045 reports `actionBound` only when `Boolean(req.actionHash)` and the decision hash matches. Because WF-040 does not create an action hash, this is false for the current normal path.
5. WF-040 Select Authorized Tools then requires a valid APPROVED decision for high-risk actions, including `actionBound === true`. It therefore fails closed.
6. WF-045 is only a validation Code node in the inspected draft; no durable approval request/decision store or authenticated approver retrieval was found in that workflow.

This is a safe failure mode, but it is not a complete approval workflow. A user-supplied boolean or unbound approval flag must not be used to bypass it.

## Why the current order is problematic
Approval must bind to the exact action being authorized, including tenant, requester, selected tool identity/version, canonical arguments, and relevant risk/policy context. The current order asks the approval manager before the selected tool and canonical action payload exist. The Worker request hash is a signed ingress-payload hash; it is not a substitute for the Agent Core's action fingerprint or the selected tool/action approval hash.

## Minimal safe design (not implemented)
1. Perform trusted-context validation and planning.
2. Discover eligible tenant-scoped tools without granting execution permission.
3. Select the exact tool/version and validate arguments against its input schema.
4. Construct a canonical action fingerprint using the same stable identity/argument fields used by the existing FastAPI dispatcher and durable approval store. Do not invent a second incompatible fingerprint.
5. Persist a pending approval request in the existing authoritative approval store; bind tenant, requester, tool/version, exact argument snapshot, fingerprint, expiry and separation-of-duties constraints.
6. Retrieve the approver's decision from that store using authenticated approver identity; verify distinct approver, tenant/request/action binding and timestamps.
7. Only then pass the immutable approved action snapshot to WF-043. WF-043 must still enforce durable idempotency and adapter readiness independently.
8. Keep read-only/low-risk operations on the existing policy path where permitted. Do not require approvals for all requests.

## Existing safeguards to preserve
- FastAPI dispatcher already has tenant/actor-bound fingerprinting and durable approval snapshot validation. Reuse its semantics rather than introducing a competing approval ledger.
- WF-045's fail-closed checks for tenant/request/requester/action hash, distinct approver and expiry are useful controls.
- WF-043 must remain fail-closed while persistent idempotency and concrete adapters are missing.

## Gate
| Requirement | Status |
|---|---|
| Risk classification in WF-040 | Present |
| Exact selected tool before approval | Not present in current order |
| Canonical action hash supplied to WF-045 | Not present |
| Durable pending approval persistence in WF-045 | Not found |
| Authenticated approver decision retrieval | Not found |
| Tenant/request/requester/action binding checks | Validation code present; no backing source verified |
| Executor persistent idempotency and adapter | Explicitly not connected |
| High-risk end-to-end approval test | Not run; not currently possible from inspected contracts |

## Outcome
High-risk actions remain blocked, as they should, until approval is bound to the exact selected action and backed by the existing durable approval system. Do not weaken WF-045 or the WF-040 approval gate. Reconcile this flow with FastAPI's current approval persistence and dispatcher fingerprint before changing node order or adding storage.
