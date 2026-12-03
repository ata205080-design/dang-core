# Phase 236 — Private Membership Helper Baseline Guard

Date: 2026-12-03
Repository: `ata205080-design/dang-core`
Branch: `feature/firebase-gemini-chat-first`
Verified code head before this report: `164178a2aefce02b12d229536b5802965278dc2f`

## Implemented

Extended `deployment_baseline_content_contract_error` to require the separate deployment baseline to define both canonical membership helpers before any dependent RLS policy:

- `private.has_org_role(uuid, text[])`
- `private.is_org_member(uuid)`

The static SQL contract now verifies:
- `SECURITY DEFINER`.
- A fixed `search_path` of `pg_catalog, public`.
- `EXISTS` against `public.organization_members`.
- Exact organization match against `p_org_id`.
- Actor match against `auth.uid()`.
- Active membership status.
- Role membership against `p_roles` for `has_org_role`.
- Explicit EXECUTE grant to `authenticated`.
- Explicit function EXECUTE revokes from `PUBLIC`, `anon`, and `service_role`.
- Private schema USAGE is granted to `authenticated` and revoked from `PUBLIC`, `anon`, and `service_role`.
- Helper definitions precede policies that depend on them.

The validator strips SQL comments before checking, so comments cannot satisfy the contract.

## Test coverage

Added/updated fixtures to model the reviewed membership semantics and least-privilege grants. Added negative tests proving that:
- A helper using non-active membership is rejected.
- A missing authenticated EXECUTE grant is rejected.
- A missing explicit PUBLIC/anon/service_role function revoke is rejected.

## CI evidence

All required workflows passed on `164178a2aefce02b12d229536b5802965278dc2f`:

| Workflow | Run ID | Result |
|---|---:|---|
| Python Quality | 47160995533 | success |
| Google Play RTDN Ordering SQL | 47160995128 | success |
| Squid Egress Proxy Runtime | 47160995202 | success |

Python Quality reported:
- 1,196 tests passed.
- Ruff: all checks passed.
- 85 SQL contract tests passed.
- Active migration inventory and dependency audit completed.

## Important boundary

This is a validator and test improvement, not the authoritative baseline itself. The canonical Supabase catalog's current helpers rely on Supabase `auth.uid()` and UUID user IDs. Phase 227's selected Firebase server-mediated model instead verifies Firebase UID as TEXT and uses backend-side trusted database authorization. Those models are not interchangeable. The clean-install baseline must not silently freeze the legacy `auth.uid()` identity model as the final Firebase trust boundary.

## Gate

**Phase 236 static membership-helper baseline guard and CI: PASS.**
**Authoritative clean-install baseline: NOT READY.**
**Firebase UID / PostgreSQL identity reconciliation: BLOCKED pending full cross-layer design and implementation.**

No live database changes, migrations, deployment or PR merge were performed.
