# Phase 235 — Baseline Function Dependency Audit

Date: 2026-12-03
Repository: `ata205080-design/dang-core`
Branch: `feature/firebase-gemini-chat-first`
Verified code head: `8fbaf57083168fe7d8083e6cc6cba5226b0be40f`

## Scanner result

The Phase 230 SQL source scanner now distinguishes function calls from relation references. Foreign-key expressions such as `REFERENCES public.organizations(id)` no longer become false function prerequisites.

Across all 53 active timestamped feature migrations:
- 70 function definitions found.
- 118 distinct qualified call-like references found.
- 11 application relation prerequisites remain.
- Exactly two application helper function prerequisites remain after excluding functions defined by feature migrations, relation identifiers and platform-managed schemas:
  - `private.has_org_role(uuid,text[])`
  - `private.is_org_member(uuid)`

The two helper functions are not defined by the active 53-migration feature stream and therefore must be supplied by the separate clean-install baseline before tenant RLS policies and feature migrations are replayed.

## Canonical catalog verification

Read-only catalog queries against the canonical Supabase project confirmed both helper functions exist:
- Owner: `postgres`.
- Both are `SECURITY DEFINER`.
- Both set a fixed `search_path` of `pg_catalog, public`.
- Both check `organization_members` against `auth.uid()` and require active membership.
- Both have effective EXECUTE for `authenticated`; neither has EXECUTE for `anon` or `service_role`.
- The `private` schema grants USAGE to `authenticated`, not to `anon` or `service_role`.

The baseline must recreate these helper functions with the reviewed security properties before creating policies that call them. Their semantics must be covered by negative tests for inactive membership, cross-tenant access, role mismatch and null identity.

## CI evidence

All three required workflows passed on `8fbaf57083168fe7d8083e6cc6cba5226b0be40f`:

| Workflow | Run ID | Result |
|---|---:|---|
| Python Quality | 47158490641 | success |
| Google Play RTDN Ordering SQL | 47158490456 | success |
| Squid Egress Proxy Runtime | 47158490551 | success |

Python Quality reported:
- 1,192 tests passed.
- Ruff: all checks passed.
- 85 SQL contract tests passed.
- 53 active migrations scanned.
- The function prerequisite candidates were exactly the two private helpers listed above.

## Gate

**Phase 235 function dependency scanner and source-level audit: PASS.**
**Authoritative clean-install baseline: NOT READY.**

No live database changes were performed. No migration was applied. No PR was merged and no deployment occurred.

Next: extend the baseline content gate to require the private schema and both helper functions, then correct the default function ACL contract to revoke the PostgreSQL global PUBLIC EXECUTE default separately from schema-scoped grants.
