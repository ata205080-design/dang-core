# Phase 111 — Provider Usage Receipt Source Audit

Date: 2026-11-29
Branch: `integration/dang-backend-safe-consolidation-2026-11-29`
Status: read-only n8n inventory and execution inspection; no workflow changed or executed.

## Objective

Identify whether existing DANG workflows already produce trustworthy provider usage/cost receipts that could support the user-approved tool charging policy, without creating duplicate modules or enabling billing.

## Inventory and runtime evidence inspected

- n8n workflow inventory: 102 workflows returned.
- Read-only details: DANG Central Agent WF-040; WF-041 Task Planner; WF-012 Gemini Executor; WF-013 Model Router; WF-016 Token & Usage Tracker; WF-043 Tool Executor; WF-050/052 MCP; WF-053 API Connector Manager; WF-054 Credential Vault; WF-056 Integration Registry; WF-063/064 service monitoring; DANG Tool Execution Gateway.
- Execution metadata inspected for WF-013, WF-016, DANG Tool Execution Gateway, and WF-040.
- Execution payloads inspected for Tool Execution Gateway execution 143 and WF-013 execution 109 and 80.
- No workflow was executed, modified, activated, or published.

## Findings

### 1. WF-016 Token & Usage Tracker is not implemented

Its only functional node is a contract normalizer that returns `SCAFFOLD_ONLY`, `integrationReady: false`, and states no external system was called. Execution search returned zero executions for this workflow.

It does not currently record Gemini tokens, provider usage receipts, external tool costs, or billing events.

### 2. WF-012 Gemini Executor is also a scaffold

Its input normalizer returns `SCAFFOLD_ONLY`; no Gemini provider call or usage receipt is implemented in this workflow.

### 3. WF-013 contains a real model-call node, but usage metering is not connected

The inspected WF-013 graph contains a Google Gemini LLM chain/model node. However:
- the router explicitly emits `costEstimated: false`;
- `usageTrackingConnected: false`;
- provider health and capability checks are not completed in the routing result;
- no receipt verification or call-to-billing handoff is present in the inspected graph;
- the `resolveOnly` path intentionally stops after model capability resolution and returns `modelCallMade: false`, `costIncurred: false`.

The inspected WF-013 executions 109 and 80 used this capability-resolution path; they are not evidence of a billable Gemini inference. Execution 109 used test identity values. These records must not be used to charge a tenant.

A real model node being present in a draft graph is not proof that a provider call happened, nor does the graph currently establish trusted billing evidence.

### 4. DANG Tool Execution Gateway produces outcome evidence, not cost evidence

The gateway has strict tenant, actor, registry, tool-version, workflow-ID, and idempotency validation. In inspected manual execution 143, the submitted actor and registry data were explicitly unverified/cross-tenant and client-supplied. The gateway rejected the request with:
- `UNVERIFIED_OR_CROSS_TENANT_ACTOR`
- `UNVERIFIED_TOOL_REGISTRY_BINDING`

No child workflow was invoked. The n8n execution itself completed successfully because the fail-closed rejection path ran as designed. This is a security-validation test, not a billable tool execution.

The gateway's normalized terminal states still do not include provider cost receipts or independently verified usage quantities.

### 5. Tool executor and connector workflows are preflight/scaffold only

- WF-043 Tool Executor validates tenant, tool, capabilities, approval, and idempotency preconditions, then explicitly blocks with `BLOCKED_ADAPTER_NOT_CONFIGURED` or `BLOCKED_FAIL_CLOSED`.
- WF-050 MCP Gateway, WF-052 MCP Tool Execution, WF-053 API Connector Manager, WF-054 Credential Vault, and WF-056 Integration Registry return `SCAFFOLD_ONLY`.
- WF-063 and WF-064 service health/quota workflows are scaffolds.
- WF-040 notes that child modules remain selection-only/scaffolds and external side effects are disabled pending adapter, signed identity propagation, persistence, and approval verification.

### 6. Workflow inventory status

The inventory search returned 102 workflows, all marked inactive in the returned listing. The five cost/billing workflows previously inspected (WF-065, WF-084, WF-085, WF-105, plus the execution gateway) were not changed in this audit. Inactive state alone does not prove that a workflow is safe or fully tested; it means no production activation was observed through the inventory.

## Conclusion

**No existing n8n module currently provides sufficient verified evidence to charge for either Gemini usage or external tool execution.**

The project has:
- an existing BillingService and authenticated Supabase billing RPC in backend code;
- a real Google Gemini model node in WF-013;
- an outcome-normalizing Tool Execution Gateway;
- a Token & Usage Tracker scaffold;
- a Tool Executor preflight scaffold.

But it does not yet have:
- a verified Gemini provider usage receipt captured after a real inference;
- a trusted cost-evidence envelope bound to the exact DANG tenant and execution;
- a durable evidence-to-billing reconciliation path;
- an implemented WF-016 usage tracker.

## Recommended next implementation boundary

Do not build a parallel n8n billing engine. Preserve WF-016 as the intended usage-tracking module and existing backend BillingService as the billing authority.

The next safe technical design should distinguish two cost sources:
1. **Google model usage:** obtain provider-reported input/output usage metadata from the actual Gemini response, preserve provider/model/API-surface identity, and verify that the receipt belongs to the exact server-generated request/execution. A model selection or capability-resolution result is not billable.
2. **External tool usage:** obtain a provider/platform receipt or independently authenticated metering event for the exact external operation. An n8n execution status or child workflow response is not enough.

Before automatic billing:
- recover canonical migration sources and verify the actual billing schema/rates;
- define provider-specific receipt adapters and a durable reconciliation lifecycle;
- preserve user-token isolation and existing authenticated BillingService contract;
- add tests for no-call, successful call with receipt, failed call with attributable cost, failed call without cost, missing receipt, mismatched tenant/request, duplicate/replay, and billing outage.

## Scope protection

This audit is text/runtime-billing focused. Legacy audio/STT/TTS nodes observed in the catalog were not changed and are outside the approved DANG product scope.

## Change boundary

No source code, tests, migration, database, pricing catalog, n8n workflow, Cloudflare Worker, Neon project, secret, payment setting, deployment, PR merge, or default branch was changed. No provider call or charge was made. This phase is a read-only audit report.
