# Phase 93 — Agent Request and Capability Boundary Audit

Date: 2026-11-29

## Scope

Read-only review of the authenticated `POST /v1/agent/run` path, `AgentCore`, conversation memory, and production runtime factory. This phase deliberately does not introduce new product-mode permissions or alter the existing RLS, role allowlists, Guardrails, approval, billing, or conversation-memory architecture.

## Confirmed controls

- The API authenticates the Supabase bearer token and resolves the active organization membership server-side.
- The organization ID used to create `TrustedExecutionContext` comes from the authenticated identity, not from model output.
- Conversation history and summaries use the user-token-backed Supabase RPC path and bind both the authenticated user and organization.
- Tool discovery is tenant-scoped; the effective role allowlist is intersected with the tool/workflow registry roles.
- Tool side effects pass through Guardrails and the existing dispatcher. In production, the dispatcher uses Supabase-backed per-tool idempotency/approval persistence rather than its in-memory fallback path.
- The existing n8n adapter remains the active execution adapter. This audit does not change it.

## Confirmed gaps

1. **No durable whole-AgentRun lifecycle:** the request route invokes `AgentCore.handle` directly. The reviewed path does not reserve a durable AgentRun before planning, persist an immutable plan envelope, or record each AgentCore step in the durable run-step tables. The current Supabase execution persistence is durable for individual tool execution/idempotency and approvals, not a complete resumable AgentRun.
2. **Product modes are not server-enforced:** `AgentRunBody` has no selected product mode and `TrustedExecutionContext` has no personal/organization/customer scope or capability-grant version. The three product modes defined in the architecture audit (personal, customer response, combined) are therefore not implemented as backend authorization boundaries.
3. **Data classification is hard-coded:** the API calls AgentCore and conversation summarization with `data_classification="internal"`. No per-organization or per-resource classification resolver is present in this route.
4. **No independent capability grants:** tool permissions are currently derived from trusted role allowlists. This preserves current tenant/role security but does not implement narrower per-user, per-mode grants.

## Safe implementation order

1. Recover the exact seven canonical baseline migrations. Do not invent or reconstruct them.
2. Map existing user, organization, subscription, entitlement, role, tool, memory, approval, and audit records to the capability design. Avoid duplicate tables/ledgers.
3. Add a server-side capability resolver that intersects (never widens) current role permissions with verified user/organization entitlements and the selected mode. A client-selected mode alone must never grant access.
4. Add separate personal and organization resource scopes with RLS and immutable capability-version snapshots. Combined mode must preserve two separate scope handles; never merge memory namespaces.
5. Wire whole-run reservation and immutable plan persistence before enabling resume/recovery. Individual tool idempotency is not a substitute for AgentRun durability.
6. Replace hard-coded classification only after an authoritative classification source and fail-closed policy are defined.
7. Test tenant/user spoofing, personal-to-org and org-to-personal leakage, mode downgrade/revocation during a run, cross-scope memory access, approval continuation, and side-effect replay.

## CI observability correction

The Python Quality workflow previously ran the strict canonical baseline source gate as the first step of its single test job. Since the seven exact baseline sources remain missing, that step prevented the independent Python/lint/disposable-Postgres checks from running. The workflow was changed to run the baseline gate as a separate job, so the test job can execute independently and report its own result. The overall workflow remains blocked until the baseline gate is satisfied; no gate was weakened or removed.

## Verification and preservation

- All reviewed code and the workflow edit are on `integration/dang-backend-safe-consolidation-2026-11-29`.
- The Python Quality workflow edit was fetched back and verified after commit.
- No application runtime, database schema, Supabase/Neon project, Storage policy, n8n workflow, Cloudflare setting, payment/billing setting, secret, production deployment, pull request merge, or default branch was changed.
- CI for the new commit was queued at the time this report was written. No tests are claimed as passed.

Phase 93 is an implementation-readiness audit. It is not a production approval or freeze.

## CI follow-up observation

After separating the Python Quality baseline gate from its test job, the workflow was triggered again. Both jobs still completed as failures with `steps=null` and `logs_url=null`; the independent Google Play RTDN SQL workflow also failed with no step metadata. Fetching the job log returned GitHub's `BlobNotFound` response. This means the GitHub Actions execution/log surface is currently not providing evidence of any command-level failure or success. The source change removes the known sequential baseline-gate blocker, but does not repair or explain this runner/log availability problem. Repository-side code changes cannot safely resolve an Actions service/runner observability failure without job logs or repository runner/settings access.
