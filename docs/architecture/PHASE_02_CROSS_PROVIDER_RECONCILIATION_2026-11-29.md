# Phase 02 — Cross-Provider Identity and Schema Reconciliation (Read-only)

**Date:** 2026-11-29  
**Branch:** `integration/dang-backend-safe-consolidation-2026-11-29`

## New verified findings

### Supabase project identity — VERIFIED FOR DANG

The DANG repository's own `docs/database/baseline-migrations.json` declares `project_ref: xxcofgrqofonjqrckkze`. The connected Supabase account returns that same project as `DANG`, `ACTIVE_HEALTHY`, region `eu-central-1`. Its live migration ledger returns all seven exact versions/names in the repository manifest, and its live catalog contains the DANG organization, membership, conversation, agent, knowledge, workflow/tool registry, run, and audit tables. Cloudflare's read-only Worker settings also bind `DANG_SUPABASE_URL` to this same project URL.

**Correction:** the earlier comparison against `iljeopryjyrngdyzifgz` was a cross-project reference error; that ID belongs to a separate Universal AI Agent Platform context, not this DANG repository's declared baseline. The DANG canonical Supabase reference is therefore `xxcofgrqofonjqrckkze` based on mutually matching repository manifest, live migration ledger, project name, catalog, and Worker URL. No project ID was changed and no database mutation was performed.

### Neon production/validation schema divergence — CONFIRMED

Read-only schema diff for Neon project `dang-enterprise`, database `neondb`:
- Production branch: `br-blue-grass-bgorm7vy`
- Validation branch: `br-lively-bird-bgtshqql`

The validation branch contains the DANG application schemas `dang` and `dang_private`, plus `neon_auth`, and a large application schema diff compared with Production. The production branch's earlier read-only inventory showed no DANG application schema objects. The exact diff was returned by Neon; it is not a guessed count. No schema promotion, branch reset, merge, or data copy was performed.

This is a topology/configuration issue to classify, not authorization to move data. Need determine whether Neon is intended as an isolated Gateway/Auth test environment or an active DANG runtime dependency. Canonical product identity/data authority remains unresolved until reconciled against Supabase.

### Cloudflare

The Cloudflare account identity call succeeded, but the available read-only call did not establish Worker script bindings, routes, Durable Object namespace bindings, or deployment versions. No Cloudflare resources were changed.

## Supabase read-only verification and advisor results

- Project details, all applied migration versions, and the live table catalog were successfully read from DANG project `xxcofgrqofonjqrckkze`.
- All seven applied baseline migration versions match the repository manifest exactly; their original SQL source files are still missing from the inspected repository trees.
- The live catalog confirms RLS enabled on the listed DANG public tables.
- Security Advisor currently reports two warnings: authenticated execution of `public.create_organization(text,text)` as SECURITY DEFINER, and leaked-password protection disabled. The function's intended behavior/grants must be reviewed before changing it; leaked-password protection is an Auth configuration change and should be scheduled with user impact considered.
- Performance Advisor reports 21 unused indexes. Do not drop them without workload and query-plan evidence.
- Health Advisor returned no lints.
- No schema, row, migration, key, policy, Auth setting, or index was modified.

## Phase 02 gate

**BLOCKED — identity ownership must be reconciled before any cross-provider wiring change.**

Required:
1. Confirm the intended canonical Supabase project ID from the account owner and restore read-only access.
2. Confirm Neon production branch purpose and whether its empty application schema is intentional.
3. Confirm whether Neon Auth is test-only or part of runtime; align issuer/JWKS claims with the canonical identity provider without changing active services.
4. Inspect Cloudflare test Worker bindings and deployment source read-only; do not deploy.
5. Only after these are evidenced, test a valid signed user request end-to-end.

No Supabase migration, Neon schema/branch change, Cloudflare deployment, n8n activation, PR merge, or production deployment was performed.


## Historical migration provenance search

Read-only GitHub tree inspection was performed across the currently listed repository branches:
- `feature/tool-execution-core`
- `feature/google-rag-ingestion-completion`
- `fix/gateway-idempotency-replay-guard`
- `feature/operation-ledger-outbox`
- `audit/supabase-gateway-readiness-2026-11-28`

The seven applied baseline source files listed in `docs/database/baseline-migrations.json` (versions dated 2026-11-16 and 2026-11-26 15:05–15:10) were not present in the migration trees of those inspected branches. Later feature migrations are present, including execution, RAG, billing, Google Play, account deletion, and run-step recovery migrations.

This confirms the seven baseline source files cannot be recovered from the currently inspected branch trees. It does not prove no copy exists in an unlisted repository, external backup, local workspace, or prior artifact. Do not synthesize their contents from a generated schema candidate or apply a reconstructed baseline to canonical Supabase. Next safe route is to locate an authoritative backup/export or the original migration source in another repository/artifact, then compare checksums and applied migration history.

## Superseding correction

The repository manifest and live Supabase migration ledger conclusively align on DANG project ref `xxcofgrqofonjqrckkze`. The earlier `iljeopryjyrngdyzifgz` comparison was unrelated to DANG and must not be used as its canonical reference.


## Phase 03 read-only continuation — 2026-11-29

- Neon project `dang-enterprise` has exactly two ready branches: default `production` (`br-blue-grass-bgorm7vy`) and child validation branch `dang-migration-validation-2026-11-25` (`br-lively-bird-bgtshqql`). Production's `neondb` tree contains only `public`; validation contains substantial DANG schemas `dang`, `dang_private`, and `neon_auth`. No promotion/reset/copy was performed.
- Cloudflare read-only account inspection found Worker scripts `dang-gateway-test` and `dang-gateway-test-login`. The test Gateway has bindings for HMAC, n8n webhook secret, a webhook-test URL, Durable Object namespace `GatewayReplayGuard`, Supabase publishable key and URL matching DANG project `xxcofgrqofonjqrckkze`, plus Hyperdrive `DANG_TEST_DB`. Its latest deployment routes 100% to version `aa5ed8c7-9b6f-4ba2-9a2c-76daf3ab69b9`; no route is configured in script metadata. This is still a test Worker, not a Production route.
- n8n Central Execution Agent `M7cQ53bNKkUCEHto` is inactive and not published. Its nine-node draft validates envelope, calls Cloudflare proof verification, and gates WF-040. The child workflow's internal dispatcher explicitly reports selection-only / not invoked; no dynamic module dispatch or business side effects are enabled. No workflow was edited or activated.
- Supabase Security Advisor: two warnings as above; Performance Advisor: 21 unused indexes; Health Advisor: no lints.

## Updated gate

The false Supabase project-ID blocker is cleared. Remaining blockers are Neon role/topology classification, original baseline SQL source provenance, Cloudflare positive-auth route proof, n8n draft publication/positive integration validation, and CI runner availability. No live service was changed.


## Supabase function and RLS verification — 2026-11-29

A read-only catalog query on `xxcofgrqofonjqrckkze` confirms 14 public tables, all 14 with RLS enabled, and 48 public policies. The only public SECURITY DEFINER function is `create_organization(text,text)`; its definition fixes `search_path` to `pg_catalog, public`, rejects null `auth.uid()`, creates an organization with the caller as creator, and creates an active owner membership. Catalog privileges confirm authenticated EXECUTE=true and anon EXECUTE=false. This appears consistent with self-service organization creation; retain it pending application-level authorization/rate-limit review rather than revoking it solely to silence the advisor.

Auth leaked-password protection remains disabled (Security Advisor warning). Enabling it is a project Auth setting change and is not performed in this read-only phase. The 21 unused-index notices are informational and no indexes were dropped.


## Cloudflare Worker route-level identity split — verified from deployed test script

Read-only retrieval of the deployed `dang-gateway-test` script shows two different request paths inside the same Worker:

1. `POST /v1/agent/execute` calls `verifySupabaseMembership`: it validates the access token through the DANG Supabase `/auth/v1/user` endpoint, looks up `public.organization_members` scoped by `organization_id` and `user_id`, requires exactly one active membership and an allowed role, then signs a short-lived gateway proof whose issuer is the Supabase `/auth/v1` URL. The Worker binding `DANG_SUPABASE_URL` matches `https://xxcofgrqofonjqrckkze.supabase.co`.
2. `POST /v1/conversations[/<uuid>/messages]` instead calls a local `verifyJwt` implementation whose issuer/audience and JWKS are hard-coded to a Neon Auth endpoint, and uses Hyperdrive `DANG_TEST_DB` to call Neon schema function `dang.accept_gateway_context`.

This is a concrete dual-identity/dual-database legacy path, not merely an abstract binding mismatch. The Supabase-backed Agent route and Neon-backed Conversations route coexist in the same deployed test Worker. Do not remove or change the legacy route until repository/mobile references and current callers are inventoried; do not promote this Worker. The safe completion is to make the Supabase-backed route the sole approved DANG runtime path after positive end-to-end verification, then separately retire or explicitly isolate the Neon-backed legacy path with owner approval.

The Worker script's `workers.dev` subdomain is enabled, although script metadata reports no custom routes. Its configured n8n target is the test webhook `https://ata66.app.n8n.cloud/webhook-test/dang-agent-core`; this remains a test destination, not a published production webhook. No Worker code, binding, route, secret, Durable Object, or deployment was changed.

## n8n execution evidence clarification

The n8n Central Execution Agent has 19 recorded executions, all with n8n execution status `success`; these are manual test runs, not production executions. The most recent Execution 129 ends at `DANG Reject Unverified Gateway` with `SIGNATURE_INVALID`, `securityContext.verified=false`, and `businessOperationExecuted=false`. Thus "success" means the negative test workflow completed successfully by blocking the forged request; it does not prove a valid request path.

The central workflow is inactive and not published. WF-040 is also inactive/not published. Its graph calls the task planner, approval manager, tool selector, tool executor, observation, queue, recovery, and task-history subworkflows, then its additional module router explicitly marks dispatch as `SELECTION_ONLY`, `invoked:false`; dynamic module execution remains disabled. No n8n workflow was edited, activated, or published.

## Updated safe next step

Before any code or live Worker change:
- inspect repository/mobile clients for use of `/v1/conversations` and `/v1/agent/execute`;
- add or complete a disposable positive-path test using a real Supabase test user and active test organization membership;
- validate HMAC proof, replay rejection, tenant/user binding, and the n8n test webhook response end-to-end;
- keep Neon branch and legacy route intact until caller inventory and compatibility evidence permit a safe retirement plan.


## n8n child-workflow publication inventory — 2026-11-29

Read-only details were retrieved for WF-041 through WF-048. All eight child workflows are inactive, have publication status `not_published`, no active version, and zero registered triggers. Their definitions and prior manual test records remain present. The parent WF-040 and Central Execution Agent are also inactive/not published. Do not activate these workflows as a batch: first validate the positive Gateway path, input/output contracts, tool risk gates, approvals, retry/recovery semantics, and credential dependencies in a controlled test window.

The connected n8n instance context reports 19 manual executions of the Central Execution Agent, all with n8n execution status `success`; the latest Execution 129 is a negative forged-signature test that completed by blocking the request. This is successful test harness execution, not evidence that the business-operation path works.

## Current execution gate summary

- DANG Supabase identity and live migration ledger: verified.
- Supabase table/RLS catalog: 14/14 public tables with RLS; 48 public policies.
- Supabase security: one intentional-looking SECURITY DEFINER organization-creation function reviewed; leaked-password protection remains disabled and is a hardening task.
- Supabase performance: 21 unused-index notices, not acted on.
- Cloudflare test Worker source: exact byte-for-byte match with integration-branch source; canonical agent route uses Supabase; legacy conversation route still uses Neon.
- n8n: negative proof rejection works; positive E2E is not proven; parent and eight child workflows are not published.
- Neon: validation branch is the named migration-validation child; default production branch currently has no DANG application schemas. No branch or schema operation performed.
- GitHub CI: runner acquisition failure remains unresolved; test results are not available.

No source implementation or live provider resource was changed in this continuation; only audit and operational documentation was updated.


## Supabase membership-policy compatibility check — 2026-11-29

Read-only inspection of the live `pg_policies` catalog confirms:
- `organization_members_select` allows an authenticated user to read their own membership row (`user_id = auth.uid()`) or lets owner/admin/manager roles read organization membership through `private.has_org_role`.
- INSERT and UPDATE membership policies restrict administration to owner/admin and prevent direct assignment/update of the owner role.
- DELETE is limited to owner/admin and prevents deleting an owner membership.
- Organization SELECT requires `private.is_org_member(id)`; organization UPDATE requires owner/admin.
- The Cloudflare Agent route queries membership with both requested organization ID and the Auth-derived user ID, then requires exactly one active membership. This is compatible with the self-row RLS branch and avoids relying on the broader manager-read branch.

This supports the intended least-privilege membership lookup design at the policy-contract level. A real user-token request is still required to prove the live REST/RLS path. No RLS policy was changed.


## CI and migration provenance gate hardening — 2026-11-29

A read-only scan of all six relevant repository branches (`main`, `feature/tool-execution-core`, `feature/google-rag-ingestion-completion`, `audit/supabase-gateway-readiness-2026-11-28`, `fix/gateway-idempotency-replay-guard`, and the safe integration branch) found none of the seven original canonical baseline SQL source files. The live DANG Supabase migration ledger remains correct; this is a repository reproducibility/provenance gap. No SQL was synthesized from the live schema and no migration was applied.

The existing checker `scripts/check_migration_baseline.py` supports `--strict`, and `tests/test_migration_baseline_guard.py` explicitly tests that strict mode fails while the seven exact source files are missing. However, the `Python Quality` workflow had invoked the checker without `--strict`, allowing the CI step to pass despite that known release blocker. This has now been corrected in the integration branch: the workflow invokes `python scripts/check_migration_baseline.py --strict`. This is a CI-only guard change; no application runtime, migration, database, or provider resource was changed. The expected gate will remain red until the exact original SQL sources are recovered from their provenance, not reconstructed.

GitHub Actions runs on the integration branch currently terminate in approximately 2–3 seconds with one job and zero steps (no runner log/step output). This is an infrastructure/runner acquisition failure before test execution, not evidence that pytest or SQL tests failed. No rerun or additional Actions run was requested, to avoid unnecessary quota usage.

## Remaining Phase 03 execution gates

1. Recover the seven original migration files from authoritative source history or deployment artifact; if provenance cannot be found, keep release blocked and require a separately reviewed baseline-recovery plan.
2. Resolve GitHub Actions runner availability without broad repeated retries.
3. Run the existing Python + disposable PostgreSQL suite after CI can acquire a runner.
4. Execute the positive Supabase-authenticated Gateway → HMAC/replay → n8n test-webhook flow with a disposable user and organization membership.
5. Inventory external/mobile callers before changing the legacy Neon conversation route.
6. Verify Neon runtime ownership before any schema/branch migration.


## Historical provenance search and CI runner result — 2026-11-29

The seven missing baseline migration paths were also queried against the repository's Git commit history using their exact canonical paths. GitHub returned no historical commits for any of the seven paths. Together with the six-branch recursive tree scan, there is currently no recoverable source copy in the inspected repository history/branches. This does not prove that no external deployment archive or developer workstation copy exists; those are the next authoritative recovery sources. No reconstructed SQL was created.

After adding `--strict`, GitHub automatically attempted the normal integration-branch push workflows. The latest Python Quality run (`46248523980`) ended in failure after approximately two seconds; its job has zero steps and no runner name. The RTDN SQL workflow failed similarly. This confirms that the strict migration check has not yet executed and that no pytest/SQL outcome can be claimed. Repeated reruns were not initiated.

## Gateway test coverage boundary

The repository's `tests/test_cloudflare_gateway_supabase_auth.py` currently contains static source-contract tests for:
- Supabase Auth `/auth/v1/user`;
- same-token, tenant-and-user-scoped membership lookup;
- membership-derived role/department and signed proof propagation;
- no service-role key use;
- body size limits and HMAC canonical fields;
- n8n verification/rejection graph and credential reference consistency;
- configurable, HTTPS-only n8n test/production webhook target.

These are valuable static contract tests, but they do not call Supabase with a real user token, do not exercise the deployed Worker request over HTTP, and do not prove the n8n webhook test endpoint is listening. The n8n integration test for `N8nAdapter` uses an in-process mock HTTP transport, not the live n8n instance. Therefore a live positive E2E acceptance test remains open. The n8n README explicitly notes that `/webhook-test/` is only reachable while the workflow is actively listening in the editor; keep the central workflow inactive outside an approved test window.

No additional runtime code or provider resources were changed.
