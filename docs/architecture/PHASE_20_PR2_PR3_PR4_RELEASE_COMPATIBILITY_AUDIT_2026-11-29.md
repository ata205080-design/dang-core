# Phase 20 — PR2 / PR3 / PR4 Release Compatibility Audit
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope
Read-only comparison of open draft PRs #2, #3 and #4 against the current safe integration branch and the latest verified live DANG state. One additional assertion was added to the existing Cloudflare HMAC runtime test in the integration branch. No PR was merged, no canonical migration was applied, no Cloudflare Worker was deployed, and no n8n workflow was activated.

## PR #2 — historical live gateway audit
PR #2 is documentation-only and records a 2026-11-28 snapshot. Some statements in that snapshot are superseded by later live verification:
- The PR #2 snapshot said the test Worker had no Supabase URL/publishable-key or Durable Object binding. A later live settings inspection confirmed the intended Supabase bindings and replay Durable Object binding are present on the isolated test Worker.
- The PR #2 snapshot described the deployed test Worker as Neon/Hyperdrive-backed. The later reviewed source for the Supabase-auth route uses Supabase Auth + RLS membership verification. A separate legacy /v1/conversations route still references Neon and must remain until all callers are inventoried.
- The PR #2 snapshot said no gateway/replay functions existed in canonical Supabase. That remains consistent with the later live catalog inspection for the currently reviewed application RPC names; the Worker replay guard itself is implemented as a Cloudflare Durable Object and does not require a Supabase replay table.
- PR #2 correctly identified inactive n8n workflows and lack of positive authenticated end-to-end proof. Those remain release blockers.

PR #2 can be retained as a historical snapshot, but must not be used as the current binding inventory without the later verification record. No edit to PR #2 or live settings was made.

## PR #3 — Cloudflare gateway replay guard
The PR #3 Worker source and Wrangler configuration are byte-identical to the current integration branch:
- deploy/cloudflare/test-gateway/worker.js
- deploy/cloudflare/test-gateway/wrangler.toml
- .github/workflows/ci.yml

The integration branch has one additional test-only assertion in tests/test_cloudflare_hmac_runtime.mjs: it verifies that the Durable Object identity is scoped by the authenticated tenant and user. This does not change deployed Worker code.

Source review confirms the intended replay guard tracks unique JTI and idempotency key in the tenant/user scope, and cleanup deletes only expired rows. The PR #1 Worker must not replace this implementation. However, the runtime harness has not been successfully executed in CI in this session; the latest Actions jobs report no step list/logs, so this is source-level validation only, not a passing runtime test. The test Worker remains isolated and its deployed version is not Production.

## PR #4 — operation ledger and transactional outbox
PR #4 adds a separate durable business-operation layer. It is not a replacement for existing execution persistence:
- Existing SupabaseExecutionPersistence continues to own execution idempotency reservations, approvals, run leases, and run-step state.
- PR #4 adds agent_operations and agent_outbox with a separate actor + operation-type scoped idempotency identity, transactional acceptance, lease fencing, retry/dead-letter handling, and explicit unknown_outcome quarantine.
- PR #4's own architecture document explicitly says the current synchronous ToolDispatcher is not switched to enqueue-only behavior and that the outbox worker is not wired into the production runtime or scheduled process. This is the correct safety boundary; no queue-only dispatch should be enabled until a monitored consumer exists.

### Required trust boundary before any integration
The SQL acceptance RPC is service-role-only. It receives p_actor_user_id as a parameter and verifies that the user is an active member of the organization, but a service-role call is not itself proof that the supplied actor is the authenticated caller. Any future API integration must derive actor ID exclusively from the verified Supabase identity context, never from client-supplied payload fields. The unknown-outcome resolver similarly accepts a resolver ID and verifies manager membership; its API must derive that ID from authenticated server context and write an auditable decision. These RPCs and the service-role adapter are source-only and not wired to live traffic.

### Additional integration and operational gates
- Define the composition boundary between an existing execution/run-step and a business operation. Avoid duplicate independent retries of the same side effect.
- Specify stable provider idempotency-key propagation from operation ID and a reconciliation contract for providers that cannot query operation status.
- Ensure an operation handler is allowlisted and bound to the approved tenant/tool/version, not dynamically selected from untrusted event payload.
- Add an outbox worker process with health checks, bounded concurrency, graceful shutdown, metrics, dead-letter alerting, and a manager-only reconciliation workflow before activation.
- Add disposable-database integration tests for concurrent acceptance, rollback atomicity, duplicate delivery, lease expiry, stale worker completion, actor spoofing, manager resolution, and end-to-end handler idempotency.
- Keep the existing execution persistence as the active runtime until these gates pass.

## CI state
The latest integration-branch Actions run for commit bbdbcaedba2226ec5d51d302db481029ef36a58a reports a failed job with steps: null; no job logs were available in the inspection. This does not establish that Python, Ruff, Cloudflare runtime tests, or SQL tests ran and failed. Test execution remains unverified.

## Decisions
1. Keep PR #2 as historical evidence only; use newer live-state records for current binding claims.
2. Preserve PR #3's Worker and replay implementation; retain the new tenant/user-scope assertion.
3. Do not merge PR #4 wholesale or wire its worker into active dispatch yet.
4. Do not alter the canonical Supabase project, Cloudflare deployment, or n8n activation without explicit approval.
5. Continue with isolated compatibility work and restore a functioning CI/disposable PostgreSQL test path before accepting runtime or migration changes.

## Evidence limits
This is a repository/source and read-only live-state reconciliation. No CI test success, positive live request, SQL migration replay, business side effect, or production readiness is claimed.