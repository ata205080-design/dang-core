# Database Migration Reconciliation

## Scope

This document records a read-only comparison between the canonical DANG Supabase project and the private GitHub repository. It is an operational reconciliation record, not a database migration.

## Canonical database

Project reference: `xxcofgrqofonjqrckkze`

The live `supabase_migrations.schema_migrations` table returned exactly these seven applied migrations:

| Version | Migration |
| --- | --- |
| 20261116100312 | dang_initial_private_schema |
| 20261116100324 | dang_security_and_fk_index_hardening |
| 20261116185828 | dang_auto_create_profile_on_signup |
| 20261126150525 | dang_multitenant_core_v1 |
| 20261126150631 | dang_rls_hardening_and_fk_delete_scope |
| 20261126150925 | dang_rls_tenant_scoping_and_rag_v1 |
| 20261126151030 | dang_rls_policy_performance_and_fk_indexes |

The live database inspection also confirmed that `agent_runs` has a unique constraint on `(organization_id, request_id)`, which is a prerequisite used by the approval-request migration.

## Repository state

The inspected branch is `feature/tool-execution-core`. It contains ten execution-persistence migration files:

1. `20261126180000_dang_tool_execution_persistence.sql`
2. `20261126183000_dang_approval_request_creation.sql`
3. `20261126190000_dang_approval_decisions.sql`
4. `20261126200000_dang_approval_inbox.sql`
5. `20261126210000_dang_private_approval_execution_payloads.sql`
6. `20261126220000_dang_idempotency_lease_fencing.sql`
7. `20261126230000_dang_run_step_recovery.sql`
8. `20261126233000_dang_run_step_workflow_reference.sql`
9. `20261126240000_dang_atomic_run_leases.sql`
10. `20261126250000_dang_recovery_candidate_source.sql`

The repository does not contain the SQL source files for the seven already-applied baseline migrations. The live database confirms their recorded names and versions, but that history table does not contain their original SQL bodies.

## Deployment decision

**Blocked: do not apply the ten execution migrations to the canonical database yet.**

Reasons:

- The repository cannot currently reconstruct the complete database from an empty project.
- The baseline SQL bodies must be recovered from their original authoritative source or exported from a verified schema snapshot.
- The ten new migrations need a clean-database replay and a staging replay against the exact seven-migration baseline.
- Function signatures, grants, RLS policies, trigger behavior, and migration ordering must be validated before deployment.

Do not synthesize replacement baseline migrations from the current schema. A schema snapshot is not equivalent to the original migration history and may omit historical intent, grants, policies, or function behavior.

## Required closure steps

1. Recover the exact seven baseline SQL files from the original migration source or a trusted backup.
2. Verify that each recovered file matches the recorded version and the live schema.
3. Store the baseline files in this repository without changing the live database.
4. Replay all 17 migrations on a disposable Supabase project.
5. Run security, RLS, approval, idempotency, lease-fencing, and recovery integration tests.
6. Only after explicit deployment approval, plan and execute the canonical database migration.

## Safety boundary

This reconciliation was read-only. No canonical database schema or data was changed. No workflow was activated. The feature branch remains separate from `main`.
