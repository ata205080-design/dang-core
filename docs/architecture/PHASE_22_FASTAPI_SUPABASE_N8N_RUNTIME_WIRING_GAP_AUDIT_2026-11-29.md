# Phase 22 — FastAPI, Supabase and n8n Runtime Wiring Gap Audit
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope and safety
Read-only inspection of the current integration-branch FastAPI runtime source, live canonical DANG Supabase catalog, RLS policies, and live n8n WF-040 / WF-041 / WF-042 / WF-043 / WF-045 definitions. No source code was changed in this phase. No SQL, migration, workflow, credential, deployment, or production state was mutated.

## 1. FastAPI is the intended trusted execution owner
`apps/api/src/dang/core/runtime_factory.py` wires the production Agent Core to `SupabaseToolRegistry`, `SupabaseExecutionPersistence`, `ToolDispatcher`, and `N8nAdapter`. `ToolDispatcher` constructs the tool execution payload from `TrustedExecutionContext` and the server-side tool definition. It binds the idempotency fingerprint to tool ID/version, organization ID, actor user ID, and arguments. This is the intended trust boundary and should remain authoritative.
`apps/api/src/dang/tools/adapters/n8n.py` enforces HTTPS, a minimum 32-character gateway secret, bounded timeout, no redirects, canonical JSON serialization, and strict response schema validation. Do not replace this adapter with client-side or n8n-originated identity claims.

## 2. Live Supabase registry is structurally present but empty
Read-only live inspection of canonical project `xxcofgrqofonjqrckkze` confirmed `public.tool_registry` and `public.workflow_registry` exist with RLS enabled and organization-scoped policies. Both currently contain 0 rows. The live `agent_runs` and `audit_events` tables also currently contain 0 rows.
`SupabaseToolRegistry.get()` requires an enabled tool row whose config contains `workflow_key` and `input_schema`, plus a matching enabled workflow_registry row with `n8n_workflow_id`, risk level, and required roles. It intersects tool and workflow roles. Since both registries are empty, the live dispatcher cannot resolve an approved tool. This is a safe fail-closed state; do not seed production test records just to make a positive test pass.

## 3. Execution persistence source/runtime is ahead of the live schema
`build_agent_core_runtime()` always wires `SupabaseExecutionPersistence` into `ToolDispatcher`. The adapter calls the following RPCs: `claim_agent_run`, `renew_agent_run_lease`, `release_agent_run_lease`, `reserve_execution_idempotency`, `complete_execution_idempotency`, `record_agent_run_step`, `get_agent_run_resume_state`, `create_approval_request`, `get_approved_approval_execution_snapshot`, `list_pending_approval_requests`, and `decide_approval_request`.
A live read-only catalog query of `public` and `private` found none of these functions. A live `information_schema.tables` query found no `approval_requests`, `execution_idempotency`, or `agent_run_steps` tables in either schema. The currently visible public schema includes `agent_runs` and `audit_events`, but those do not substitute for the missing approval/idempotency/step persistence contracts.
Consequently, a future registered tool dispatch that reaches `reserve_execution_idempotency` will fail against the current live database unless the missing persistence migration chain is reconciled and applied through the approved release process. The approval inbox/decision endpoints likewise reference RPCs not currently present in the live catalog. This is a source-vs-live readiness gap, not evidence that the existing source adapter should be removed.
Do not apply a migration or synthesize missing SQL from the live catalog. The migration baseline and prior compatibility audits already identify source provenance and migration compatibility risks. First recover the exact original migration sources, reconcile them against the live ledger and Phase 19 findings, and test the full upgrade chain in a disposable Supabase branch.

## 4. n8n WF-040 does not hydrate the trusted tool registry
WF-040 `Select Authorized Tools` reads `d.runtime.toolRegistry`; it does not fetch the registry from Supabase. It then invokes WF-042, whose selector accepts `d.toolRegistry` or `d.runtime.toolRegistry`. The inspected WF-040 graph contains no Supabase registry-fetch node and no trusted registry hydration step. The production FastAPI `SupabaseToolRegistry` is the authoritative registry path; n8n must not independently accept caller-supplied registry rows.
WF-042 correctly filters by tenant, enabled/approved flags, requested tool name, and role. Its isolated test selected a same-tenant approved tool and rejected a cross-tenant registry entry. However, the production parent currently supplies no demonstrated trusted registry data, so the positive selection test is only a unit-style pinned-data test.

## 5. Approval contract is only partially composed in WF-040
WF-040 creates `approvalRequest.riskCategory` but does not calculate the action fingerprint/actionHash needed to bind approval to the exact operation. WF-045 validates a supplied `approvalDecision` against tenant, request, requester, action hash, distinct approver, decision timestamp, and expiry; it does not itself read or write the durable approval store.
FastAPI already has a stronger approval path: `ToolDispatcher` creates a persisted approval request using the payload fingerprint and exact execution snapshot, and validates the stored decision before execution. The live Supabase catalog currently lacks the approval RPCs/tables used by this code. WF-045 must not become an alternative source of approval truth. Keep the FastAPI/Supabase approval path canonical and use n8n only to orchestrate/reflect its persisted state.

## 6. WF-043 intentionally prevents side effects
WF-043 preflight validates tenant/requester context, selected tool tenant, enabled/approved state, capabilities, approval, and idempotency-key format. Even after preflight passes, it returns `BLOCKED_ADAPTER_NOT_CONFIGURED`, `attempted=false`, `executed=false` because the persistent idempotency store and concrete adapter are not connected. This is correct fail-closed behavior. WF-040's final reporter currently maps only `BLOCKED_FAIL_CLOSED` to `BLOCKED_EXECUTION_PRECHECK`; it does not separately report `BLOCKED_ADAPTER_NOT_CONFIGURED`, so its final status can misleadingly become `PLAN_ONLY_NO_EXECUTION`. Fix reporting before any activation.

## 7. Distinct trust paths must remain distinct
A. FastAPI Agent Core → direct n8n Tool Execution Gateway uses `X-DANG-Gateway-Key` and the server-generated canonical tool contract. It does not pass through Cloudflare HMAC verification.
B. Client → Cloudflare `/v1/agent/execute` → n8n Central Execution Agent carries a short-lived HMAC `gatewayProof`, then the n8n central workflow calls Cloudflare `/v1/gateway/verify` and compares the returned identity with the original proof and candidate claims.
These are separate service trust paths. A request accepted by one path does not prove the other. The existing n8n test gateway rejected a synthetic cross-tenant/unverified body with `UNVERIFIED_OR_CROSS_TENANT_ACTOR` and `UNVERIFIED_TOOL_REGISTRY_BINDING`; the business execution node was not entered.

## 8. Required safe completion order
1. Recover and reconcile the exact original Supabase execution-persistence migration sources; compare their full chain with the live migration ledger and Phase 19 RAG/queue migration findings.
2. Apply no canonical migrations yet. Build a disposable branch/environment and test all required RPCs, RLS, lease fencing, approval separation-of-duties, idempotency replay/conflict, and run-step recovery.
3. In the disposable environment only, seed one non-destructive test tool and workflow row using the exact registry schema; prove FastAPI resolves the row and produces the strict n8n contract.
4. Keep FastAPI as the only trusted tool-registry and approval source. Do not add a separate n8n Supabase registry/approval authority.
5. Update WF-040 final reporting to distinguish awaiting approval, no approved connector, adapter not configured, persistent-store unavailable, execution accepted, execution failed, and independently verified success.
6. Exercise both trust paths separately with positive and negative authenticated E2E tests. Keep all workflows inactive until explicit release approval.

## Evidence limits
This phase verifies source contracts and the current live database catalog. It does not prove the missing persistence migration chain can be safely applied, nor does it prove a positive real-tool execution. No tests were run against production data and no canonical state was changed.