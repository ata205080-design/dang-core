# Phase 01 — Execution Gate and Infrastructure Baseline

**Date:** 2026-11-29  
**Branch:** `integration/dang-backend-safe-consolidation-2026-11-29`  
**Commit reviewed:** `66aa435a18a6ef4a01c364436e3f6bfb312bf572`

## Gate result

**Phase 01 is not passed.** The source tree and configuration were inspected, but the GitHub-hosted test jobs did not acquire a runner. No Python, lint, PostgreSQL, or SQL test step ran.

## GitHub Actions evidence

On commit `66aa435a18a6ef4a01c364436e3f6bfb312bf572`, GitHub created:
- Python Quality run `46244279757`
- Google Play RTDN Ordering SQL run `46244279772`

Both completed as failures within approximately two seconds. The Python job `141287781354` reported:
- `runner_id = 0`
- `runner_name = ""`
- `steps = []`
- no job log artifact (log endpoint returned BlobNotFound/404)

The RTDN job similarly had no runner/step data. Re-running earlier failed jobs produced the same pre-runner failure. This is an Actions scheduling/availability blocker, not evidence that project tests failed. The exact account-side cause cannot be established from the available job metadata.

The integration push triggers are present in `.github/workflows/python-quality.yml` and `.github/workflows/google-play-rtdn-ordering.yml`. No additional retry was issued after confirming the repeated pre-runner failure.

## CI configuration observations

- Python Quality includes the migration-source checker, pytest, Ruff, and a long sequence of disposable PostgreSQL migration/SQL tests.
- The migration-source checker runs without `--strict`; by design it reports missing applied baseline sources but does not fail solely for that condition.
- `tests/test_migration_baseline_guard.py` explicitly expects seven canonical applied migration source files to be absent and expects strict mode to fail.
- The separate Database Release Gate uses `--strict`, but is manual-dispatch only.
- An older `.github/workflows/ci.yml` remains present and still references legacy audio test files. It was not changed; DANG's current product scope remains text-only. Do not treat that legacy workflow as authorization to reintroduce audio.

## Neon read-only topology check

Project `dang-enterprise` (`square-resonance-04790902`) was inspected read-only.

- Default `production` branch: `br-blue-grass-bgorm7vy`, ready, default, database `neondb`.
- Its `neondb` database currently reports only the `public` schema and no DANG application objects in the returned structure.
- Validation branch: `br-lively-bird-bgtshqql`, ready, child of the production branch, database `neondb`.
- The validation branch contains substantial DANG schema objects in `dang` and `dang_private`, plus `neon_auth`; the schema comparison reports the validation branch has those objects absent from the production branch.

This is a material topology difference, not a change request. It is not yet known whether the Neon production branch is intentionally empty, a test scaffold, or an incomplete deployment. Do not copy schemas, promote branches, change defaults, or move identity/data authority based on this observation alone. Reconcile this with the user's intended Neon role and the canonical Supabase project first.

No Neon branch, compute, database, role, schema, or data was changed.

## Supabase and Cloudflare boundary

- Supabase MCP read-only project inspection failed with an authorization error. No database operation was attempted.
- Cloudflare identity was inspected read-only. No Worker, secret, binding, route, or deployment was changed.

## Exit criteria for Phase 01

1. GitHub Actions obtains a runner and executes the Python Quality job.
2. Ruff and pytest results are available.
3. Disposable PostgreSQL migration and SQL tests complete with visible logs.
4. Strict baseline source check is understood and the seven historical sources are recovered from authoritative history before any canonical migration operation.
5. The Neon production-vs-validation schema difference is classified with the user’s intended topology.
6. Supabase canonical project read-only inventory is restored.

Until these criteria are met, Phase 01 remains **BLOCKED / NOT PASSED**.

## Preservation record

No Supabase canonical migration, Neon schema/branch change, Cloudflare deployment, n8n workflow activation, PR merge, or Production deployment was performed.


## Superseding live Supabase verification — 2026-11-29

A later read-only session successfully inspected the repository-declared DANG project `xxcofgrqofonjqrckkze`. Its status is ACTIVE_HEALTHY; the live migration ledger exactly matches all seven versions in `docs/database/baseline-migrations.json`; catalog counts are 14/14 public tables with RLS and 48 public policies. This supersedes the earlier statement that the DANG canonical project was inaccessible. The prior check against `iljeopryjyrngdyzifgz` was an unrelated project reference and not DANG's declared canonical ref.

The only SECURITY DEFINER public function is `public.create_organization(text,text)`. Read-only definition review confirms a fixed search_path (`pg_catalog, public`), requires `auth.uid()`, inserts the creator as active owner, permits EXECUTE for `authenticated`, and denies EXECUTE for `anon`. The advisor warning is therefore documented for policy review, not treated as an automatic defect or blindly revoked. Auth leaked-password protection remains disabled and should be enabled after considering sign-in/password-change impact. Performance Advisor reports 21 unused indexes; none were dropped. Health Advisor has no lints.

No production database setting, function grant, schema, policy, or index was modified.
