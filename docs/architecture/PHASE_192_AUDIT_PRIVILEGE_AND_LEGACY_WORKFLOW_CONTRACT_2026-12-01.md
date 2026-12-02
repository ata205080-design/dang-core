# Phase 192 — Audit Event Privilege and Legacy Workflow Contract Audit

Date: 2026-12-01
Scope: read-only source inspection at commit `0292fea9b169bbb1874abfabe88333c84933def7` and read-only inspection of canonical Supabase project `xxcofgrqofonjqrckkze`.

## Executive summary

Two concrete alignment/security findings were confirmed. No database or application changes were made.

1. The canonical `public.audit_events` table has RLS enabled, but `authenticated` has table-level DELETE, UPDATE, TRUNCATE, INSERT, REFERENCES, and TRIGGER grants. Its only observed RLS policy is a SELECT policy for owner/admin/manager. RLS does not govern TRUNCATE; therefore the table-level TRUNCATE grant is a material privilege concern and must be removed through a reviewed migration after baseline provenance gates are satisfied. The lack of INSERT/UPDATE/DELETE policies currently prevents ordinary row operations through RLS, but does not neutralize TRUNCATE.
2. Legacy workflow-shaped fields remain in the Python execution contract: dispatcher fingerprint and executor payload include `workflow_id`, and the persistence adapter's run-step method accepts and forwards `workflow_id`. This is a compatibility residue inconsistent with the approved Python-native execution architecture. It is not evidence that n8n is currently running.

## Evidence

### Canonical database — `audit_events`

Read-only query of `information_schema.role_table_grants` returned these grants to `authenticated`:
- DELETE
- INSERT
- REFERENCES
- SELECT
- TRIGGER
- TRUNCATE
- UPDATE

The observed `audit_events` RLS policy set contains only:
- `audit_events_select_admin`, command SELECT, role authenticated, predicate `private.has_org_role(organization_id, ARRAY['owner','admin','manager'])`.

Catalog inspection confirmed:
- `relrowsecurity = true`
- `relforcerowsecurity = false`
- no non-internal trigger on `public.audit_events`.

No DDL, DML, grants, policies, triggers, migration, or production data were changed.

Security interpretation:
- RLS controls row visibility and row-level DML; it does not make a table-level TRUNCATE grant safe.
- Recommended target: revoke unnecessary table privileges from `authenticated`, especially TRUNCATE, DELETE, UPDATE, INSERT, REFERENCES, and TRIGGER. Grant only the minimum read access required by the application. If audit writes are required, route them through a narrowly scoped, server-authenticated append-only RPC or service boundary; do not grant clients direct mutation.
- Evaluate service_role separately and preserve only required server-side privileges.
- Add regression checks proving authenticated cannot truncate, update, delete, or directly insert audit rows; authorized server-side append remains functional; tenant-scoped SELECT remains correct.
- Do not apply a fix to canonical production until the migration baseline is recovered and the change is tested on disposable PostgreSQL 17.

### Python execution contract

At the audited commit:
- `apps/api/src/dang/tools/dispatcher.py` includes `workflow_id` in the canonical tool fingerprint and executor payload.
- `apps/api/src/dang/tools/supabase_execution_persistence.py` exposes `workflow_id` as an optional run-step argument and forwards it to the persistence RPC.
- These are legacy-shaped fields, not proof of an n8n process or active n8n connection.
- GitHub repository search for `n8n` and `workflow_id` returned no indexed matches on the default branch; that search is not exhaustive and does not override the direct source evidence from the audited feature commit.

Recommended Python-native target:
- Replace workflow-specific identifiers with neutral Python execution identity (for example, `integration_key`, `executor_kind`, and `external_execution_ref`) only after tracing every caller, SQL RPC parameter, migration, test fixture, and persisted record.
- Keep a compatibility/read strategy for historical records; do not perform a blind rename or drop.
- Add tests proving no n8n/Make/Zapier runtime, adapter, or optional execution branch is required.

## Validation and release gates

- The three CI workflows on commit `0292fea9b169bbb1874abfabe88333c84933def7` completed successfully: Python Quality #3888, Durable Run PostgreSQL Contract #237, Squid Egress Proxy Runtime #1348.
- These CI passes do not validate the proposed privilege remediation or the removal of legacy workflow fields.
- Seven authoritative historical baseline migration SQL files are still a release blocker. Do not reconstruct them from schema snapshots.
- No production migration, schema change, data write, deployment, merge, or external integration activation was performed.
- PR #7 must remain open, Draft, unmerged, and based on `feature/dang-core-google-audio-integration`.

## Next safe steps

1. Trace `workflow_id` through all Python callers, SQL functions/RPC signatures, migration files, tests, and persisted run-step records; prepare a compatibility-safe removal plan.
2. Prepare a dedicated audit privilege remediation migration and disposable PostgreSQL 17 tests, but do not apply it to canonical production.
3. Continue recovery of the seven original baseline SQL sources from the original workspace or a verified backup.
