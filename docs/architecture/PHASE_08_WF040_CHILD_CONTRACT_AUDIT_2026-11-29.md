# Phase 08 — WF-040 Child Workflow Contract Audit
Date: 2026-11-29
Scope: Read-only inspection of live draft workflows WF-040 through WF-048.
Safety: All inspected workflows remain inactive and unpublished. No workflow was edited, executed, activated, or published.

## Summary
A concrete data-loss defect exists in the WF-040 → WF-041 → WF-045 chain. WF-041's "Build Model Resolution Request" node constructs a new JSON object rather than extending the incoming execution context. It drops fields that downstream WF-045 and WF-042 require, including `context`, `validation`, `approvalRequest`, `risk`, and potentially the tenant tool registry. WF-013 preserves only the reduced input it receives, so the dropped fields are not restored. WF-045 then evaluates the missing context as untrusted and returns `BLOCKED_UNTRUSTED_CONTEXT`; subsequent tool selection cannot reliably proceed.

This is a deterministic contract defect in the current draft graph, not a production incident: WF-040 and its child workflows are unpublished/inactive.

## Per-workflow findings
| Workflow | Draft behavior | Finding |
|---|---|---|
| WF-041 Task Planner | Validates request/tenant context, builds a planner output, then creates a compact model-resolution request and calls WF-013 in `resolveOnly` mode | The model-resolution builder drops the original execution context and downstream fields |
| WF-045 Approval Manager | Requires verified `context.tenantId`, `context.requesterId`, request ID, tenant/request/requester/action-hash binding, distinct approver, and valid decision timestamps | Fail-closed by design; receives insufficient context after current WF-041 compaction |
| WF-042 Tool Selector | Reads `toolRegistry` or `runtime.toolRegistry`; requires verified context, tenant scope, requested tools, approved/enabled entries, adapter IDs and capabilities | Cannot select when WF-041 has dropped context/registry; no persistent registry lookup is visible in this child |
| WF-043 Tool Executor | Requires tenant-bound selected tool, required capabilities, approval context and 16–128 character idempotency key | Explicitly returns `BLOCKED_ADAPTER_NOT_CONFIGURED` even after preflight; persistent idempotency store and concrete adapter are not connected |
| WF-044 Observation & Loop | Checks bounded history, tenant-bound evidence reference, execution ID and success | Evaluation only; no durable evidence store or actual loop scheduler shown |
| WF-046 Job Queue Manager | Filters a supplied queue snapshot and labels candidates advisory-only | Explicitly `BLOCKED_QUEUE_STORE_NOT_CONFIGURED`; no atomic durable claim |
| WF-047 Workflow Recovery | Allows retry only with transient failure, bounded attempts, confirmed idempotency store, no committed side effect and active lease | Decision logic only; no durable scheduler/lease implementation shown |
| WF-048 Task History | Validates and prepares sanitized tenant-scoped audit record | Explicitly says append requires persistent audit store; durable append not connected |

## WF-040 chain and key contracts
- WF-040 verifies the authenticated gateway context and creates a canonical runtime contract before invoking child workflows.
- Its main sequence calls WF-041, then WF-045, then tool selection and execution/observation/queue/recovery/history modules.
- WF-041's model-resolution request currently returns only requestId, a reduced verifiedContext, resolveOnly, a reduced request, and planner summary. It does not spread the incoming object.
- WF-013's validation/classifier/provider-registry stages spread the input they receive, but cannot restore fields WF-041 already removed.
- WF-045 expects `context`, `approvalRequest`, `approvalDecision`, and action hash data. WF-042 expects context, requested tools, and registry. WF-043 expects selected tool, approval context, risk, and idempotency key.
- The WF-040 draft itself includes multiple child calls and reporting nodes, but this does not prove a successful executable business path.

## Minimal remediation proposal (not applied)
1. Change only WF-041 "Build Model Resolution Request" so it preserves the original trusted execution envelope (e.g. spread the incoming `d`) while adding the resolver-specific request fields. Do not copy or reconstruct identity claims from model output.
2. Keep resolver-only behavior; ensure no actual model completion is triggered by the capability-resolution branch.
3. Add a contract test/fixture asserting that `context`, `validation`, `requestId`, `approvalRequest`, `approvalDecision`, `risk`, `requestedTools`, `toolRegistry`/ `runtime.toolRegistry`, and idempotency data survive WF-041 → WF-013 → WF-045/WF-042.
4. Then validate WF-045 action-hash and approver provenance; validate WF-042 registry source and tenant filtering.
5. Keep WF-043 fail-closed until a concrete adapter and persistent idempotency integration are connected. Keep queue/recovery/history fail-closed until their durable stores and atomic semantics are proven.
6. Do not activate or publish any workflow as part of this repair.

## Gate
- [x] Child workflow IDs and live draft status inspected.
- [x] Data-loss point identified in WF-041 request builder.
- [x] WF-043 explicitly blocks execution without adapter/persistent idempotency.
- [x] WF-046 explicitly lacks durable queue storage/atomic claims.
- [x] WF-047 requires durable idempotency and lease evidence before retry.
- [x] WF-048 lacks durable audit append.
- [ ] Minimal WF-041 context-preservation repair.
- [ ] Contract regression tests and safe draft-only validation.
- [ ] Positive end-to-end execution in disposable test tenant.
- [ ] Approval/registry/executor adapter integrations and durable queue/history stores.

## Outcome
The next smallest safe repair is preserving the verified input envelope through WF-041's resolver-only request builder. Execution remains blocked by design until adapters and durable persistence are connected. No existing module was replaced and no live workflow state was changed.


## Post-audit draft repairs (2026-11-29)
Two narrowly scoped changes were applied to existing **draft-only** n8n workflows after the findings above:

1. WF-041 / `Build Model Resolution Request`: the resolver request now spreads the incoming object before adding resolver-specific fields. It preserves the original user request as `originalRequest`, while setting the model-router `request` object. This retains tenant/requester context, validation, risk, approval request/decision, requested tools, registry and idempotency data across WF-041 → WF-013 → WF-045/WF-042.
2. WF-040 / `DANG Prepare Executor Contract`: the node now sets top-level `idempotencyKey` from an existing explicit key, else the canonical runtime contract idempotency key, else the verified ingress `requestId`. This makes the existing request idempotency value available to WF-043's strict preflight.

Both updates were read back from n8n and the exact code was verified. Both workflows remain `active=false`, publication status `not_published`, and `activeVersionId=null`. No workflow execution, activation, or publication was performed. WF-040 update reported only a pre-existing canvas grouping warning; no new graph validation warnings were returned for WF-041.

### Remaining blockers after the draft repairs
- No safe positive execution was run; therefore preservation is source-verified but not runtime-E2E verified.
- WF-043 still explicitly blocks with `BLOCKED_ADAPTER_NOT_CONFIGURED` after preflight because a concrete adapter and persistent idempotency store are not connected. The idempotency-key mapping does not bypass this fail-closed condition.
- High-risk approval remains fail-closed unless an action hash and a valid, tenant/request/requester-bound, distinct approver decision with valid timestamps are supplied. No approval store/UI or decision provenance was proven in this audit.
- WF-046 has no durable queue store or atomic claim; WF-047 has no durable lease/scheduler; WF-048 has no persistent audit append.
- Contract regression tests and a positive E2E through a disposable tenant remain required before any workflow can be considered ready.
