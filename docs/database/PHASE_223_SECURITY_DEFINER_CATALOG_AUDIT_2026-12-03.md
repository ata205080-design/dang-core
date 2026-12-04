# Phase 223 — SECURITY DEFINER Catalog Audit Results (2026-12-03)

Repository: `ata205080-design/dang-core`
Branch: `feature/firebase-gemini-chat-first`
Verified head: `0dfc39496592f0d84c9790e6783e3f42f89f8393`

## Result

**Disposable PostgreSQL catalog audit passed.** The Python Quality workflow applied the 53 active feature migrations to its PostgreSQL 17 test database, then audited all application `SECURITY DEFINER` functions present in `public` and `private`.

The catalog test verified **56 unique application SECURITY DEFINER functions** for:

1. Function owner equals the migration execution role in the disposable test database.
2. An explicit fixed `search_path` is present in `pg_proc.proconfig`.
3. No `$user` or `pg_temp` entry is present in the function search path.
4. The `anon` role has no effective EXECUTE privilege.
5. The `PUBLIC` pseudo-role has no EXECUTE privilege in the effective ACL.

The test reports the actual catalog count rather than assuming the 74 source-level SECURITY DEFINER declarations correspond to 74 unique final catalog signatures.


## Exact effective role matrix

The same successful CI run now pins the exact final effective EXECUTE matrix for all 56 signatures (not just the seven highest-risk RPCs):

- `authenticated` effective EXECUTE: 12 functions.
- `service_role` effective EXECUTE: 44 functions.
- Both roles: 2 functions.
- Service-role only: 42 functions.
- Authenticated only: 10 functions.
- Neither role: 2 functions.

The allowlist compares each exact `to_regprocedure` signature with the expected effective privilege booleans. It also requires the final catalog count to remain exactly 56, so a newly added, removed, overloaded, or signature-changed SECURITY DEFINER function forces an explicit ACL review and allowlist update. The generic loop separately denies effective `anon` and `PUBLIC` execution for every function.

## Test fixture issue found and corrected

The first audit execution found that disposable fixture helpers `private.is_org_member(uuid)` and `private.has_org_role(uuid,text[])` inherited PostgreSQL's default PUBLIC EXECUTE grant. The fixture was corrected to:

- Revoke all privileges from `PUBLIC`, `anon`, `authenticated`, and `service_role`.
- Grant EXECUTE only to `authenticated` and `service_role`.

The final successful run confirms that the fixture no longer exposes those helpers to `anon` or PUBLIC. This was a test-harness privilege issue; it is not evidence that the live Supabase project had the same grant.

## CI evidence on verified head

| Workflow | Run | Result |
|---|---:|---|
| Python Quality | `47130274969` | Success |
| Durable Run PostgreSQL Contract | `47130275140` | Success |
| Squid Egress Proxy Runtime | `47130275098` | Success |
| Google Play RTDN Ordering SQL | `47130265913` | Success |

Python Quality evidence:
- 1,175 Python tests passed.
- 85 PostgreSQL SQL contract tests passed.
- Ruff passed.
- All 53 active SQL migration files were recognized and referenced by at least one workflow.
- All 31 SQL contract test files were recognized and referenced by at least one workflow.
- 56 final catalog SECURITY DEFINER functions passed owner, search_path, anon and PUBLIC ACL checks.

The separate RTDN workflow also verifies `resolve_google_play_subscription_binding(text,text)` has the expected SECURITY DEFINER owner, exact fixed search_path, service-role-only execution, and correct tenant binding behavior.

## Additional application-boundary gate

The Python Quality run also passed a new AST-based RPC callsite gate:
- 61 RPC callsites found across `apps/api/src`.
- 61 unique RPC names.
- Zero dynamic RPC names outside the single reviewed conversation-store dispatcher.
- A new dynamic RPC callsite fails CI until it is reviewed and converted to a fixed literal.

The same run passed the Redis-backed chat quota integration test. Its real Redis 7 test issued 12 concurrent requests for one tenant/user with a limit of three: exactly three were accepted and nine rejected. Separate users and organizations received isolated hashed keys with expiry.

## Feature-table RLS catalog audit

The same successful Python Quality run also executes `supabase/tests/tenant_rls_catalog_contract.sql`. It verified all **20 feature-owned tables** created by the active migration chain:
- RLS is enabled on each table.
- No `PUBLIC` or `anon` policy is attached.
- `anon` has no direct SELECT, INSERT, UPDATE or DELETE privilege.
- No `PUBLIC` table grant is present.

This test deliberately excludes the baseline-owned core relations (`organizations`, `organization_members`, `profiles`, `agents`, `agent_runs`, `tool_registry`, `user_settings`, `audit_events`, `knowledge_documents`, `knowledge_chunks`, `conversations`, and `messages`). Their authoritative schema and policy contracts remain part of the unfinished baseline matrix.

## Important limits

This audit is against a disposable PostgreSQL 17 harness whose migrations are executed under the CI migration role. It does **not** prove:
- The owner or effective ACLs of functions in the canonical live Supabase project.
- That the independent clean-install baseline is valid.
- That all 53 migrations replay chronologically from an approved baseline.
- That every RLS policy expression, trigger, sequence privilege, or tenant-composite FK has been fully audited.
- That Firebase UID TEXT identity is reconciled with the UUID-based feature migration contracts.

The workflow's baseline readiness check still reports:

`NOT READY: a new authoritative deployment baseline has not been approved and replay-tested.`

## Safety

No live Supabase database was connected to or modified. No migration was applied to production. No deployment, merge, worker activation, or Billing activation occurred.

## Exit status

**Phase 223 security-definer catalog audit: passed in disposable CI.**
**Phase 219 full database contract matrix: still in progress.**
**Clean-install baseline and deployment readiness: not ready.**
