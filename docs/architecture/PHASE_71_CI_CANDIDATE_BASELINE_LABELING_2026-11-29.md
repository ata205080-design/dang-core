# Phase 71 — CI Candidate Baseline Labeling

Date: 2026-11-29

## Finding

The CI workflow already has a strict canonical baseline source gate that blocks release validation when the seven exact historical SQL sources are missing. Separately, a disposable PostgreSQL test job loads `supabase/baseline/generated-candidate-2026-11-28.sql` and checks catalog counts before applying selected feature migrations.

The latter is a candidate-schema smoke test. It is not a replay of the seven historical baseline migrations and cannot establish that the database can be reconstructed from authoritative migration history. The migration README and reconciliation document already state this distinction, but the CI step name used the phrase "generated Supabase baseline", which could be read as stronger evidence than the test provides.

## Change

- Renamed the CI step to `Smoke-test disposable generated schema candidate (not canonical baseline)`.
- Added an adjacent YAML comment stating that the generated candidate is a disposable smoke-test fixture, not canonical migration history.
- Left the SQL commands, disposable database, strict source gate, and all production deployment behavior unchanged.

## Verification

- Updated `.github/workflows/ci.yml` on the safe integration branch only.
- Fetched the file back from the same branch and verified the exact updated content and step label.
- No workflow was manually dispatched.
- No PostgreSQL test or GitHub Actions job is claimed as executed by this documentation change.

## Safety boundary

No Supabase project, schema, data, n8n workflow, Cloudflare/Neon configuration, payment setting, secret, or production deployment was modified. No migration source was synthesized or applied.

## Gate

This is a CI clarity correction only. The canonical baseline source gate remains blocked until the exact seven historical SQL files are recovered from an authoritative source. This phase is not a verified/frozen release.

## Pull-request trigger coverage

The CI workflow's `push` filter included the safe integration branch, but its `pull_request` target-branch filter did not. Added the safe integration branch to the pull-request filter so a PR targeting this branch receives the same workflow. No workflow was manually dispatched; actual runner execution remains unverified.

## Latest observed workflow metadata

Push-triggered workflow runs were created for commit `5f24a051a90c652b9c4d3aa50ed9146ff361dcd6`, and GitHub marked them failed. Read-only inspection of their job metadata showed `runner_id=0`, empty `runner_name`, and zero steps for each inspected job, including the canonical baseline source gate and the test job. Therefore these failures do not show that Python tests or SQL commands ran and failed. They also do not establish the underlying runner-allocation cause. CI execution remains unverified.
