# Phase 194 — Canonical Durable Run Deployment Gap Verification

Date: 2026-12-01
Canonical project: `xxcofgrqofonjqrckkze`
Source commit audited: `ceb7bff85286725ba147c65fbb4205991079e3ca`
Scope: read-only catalog and migration-history queries; source inspection of feature migrations. No writes or DDL.

## Executive finding

The Durable Run implementation validated by disposable PostgreSQL CI is not deployed to the canonical Supabase database. This is now supported by multiple independent catalog and migration-history observations.

## Canonical migration history

Read-only query of `supabase_migrations.schema_migrations` returned exactly the seven historical baseline migrations:

1. `20261116100312 dang_initial_private_schema`
2. `20261116100324 dang_security_and_fk_index_hardening`
3. `20261116185828 dang_auto_create_profile_on_signup`
4. `20261126150525 dang_multitenant_core_v1`
5. `20261126150631 dang_rls_hardening_and_fk_delete_scope`
6. `20261126150925 dang_rls_tenant_scoping_and_rag_v1`
7. `20261126151030 dang_rls_policy_performance_and_fk_indexes`

No Durable Run feature migration versions were present in the returned ledger.

## Canonical schema evidence

The canonical `public.agent_runs` columns currently include:
`id, organization_id, agent_id, user_id, request_id, status, request_summary, result_summary, model_provider, model_name, input_tokens, output_tokens, latency_ms, error_code, metadata, created_at, finished_at`.

The inspected relation has no `request_fingerprint` column.

Read-only catalog queries returned no matching functions for:
- `record_agent_run_step`
- `get_agent_run_resume_state`
- `suspend_agent_run`
- `resume_agent_run`

The inspected non-system base-table inventory had no `agent_run_steps`, `agent_run_checkpoints`, `agent_run_resume_requests`, `agent_run_leases`, or outbox table. The specific search for run-step/checkpoint/outbox relations returned no application-schema matches.

These observations are consistent with the feature migrations not having been applied to the canonical database.

## Source migrations versus deployed schema

The repository contains source-only Durable Run migrations:
- `20261130120000_dang_durable_run_identity.sql`
- `20261130130000_dang_durable_run_terminal_lifecycle.sql`
- `20261130140000_dang_durable_run_atomic_suspension.sql`
- `20261130150000_dang_durable_run_atomic_resume.sql`

They define run identity, lease lifecycle, atomic suspension/checkpoint persistence, and fenced resume. Their comments explicitly describe disposable CI/source-only validation and caution against production application before prerequisite validation.

The presence of SQL files and passing CI does not mean these migrations are installed on the canonical project.

## CI evidence

On source commit `ceb7bff85286725ba147c65fbb4205991079e3ca`, the following disposable CI workflows completed successfully:
- Python Quality #3892 — success
- Durable Run PostgreSQL Contract #239 — success
- Squid Egress Proxy Runtime #1352 — success

These results validate the tested CI environment only. They do not prove canonical Supabase schema deployment.

## Decision and safety gates

1. Do not apply any Durable Run migration to canonical Supabase at this stage.
2. Recover the seven original baseline SQL files byte-for-byte from the original development workspace or a verified backup. Do not reconstruct them from catalog snapshots.
3. Verify provenance and run the complete ordered migration chain on disposable PostgreSQL 17.
4. Only after the full chain and all runtime/approval-resume regressions pass, prepare a separately reviewed deployment plan. Production migration requires explicit user approval.
5. Keep AgentCore disconnected from Durable Run until those gates pass.
6. Keep PR #7 open, Draft, unmerged, and with its existing base branch. No merge or deploy was performed.

## Change record

Read-only audit only. No production table, function, grant, policy, data, migration ledger, deployment, or integration was changed.
