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
## Updated read-only inventory (2026-11-27)

A fresh read-only catalog audit confirmed:

- The canonical project still records the same seven applied baseline versions listed above.
- The current repository contains 33 timestamped SQL migration files, beginning at `20261126180000`; none is one of the seven applied baseline files.
- The live database reports 14 application tables in `public`, with RLS enabled on all 14 and estimated row counts of zero at audit time.
- The live `public` schema does not yet contain the account-deletion request table or billing tables from the later repository migrations.
- The repository's GitHub `main` branch is only the initial empty commit and does not provide the missing SQL source. The checked-out feature branch is the only source location currently containing the feature migration set.

The CI workflow uses `tests/sql/bootstrap_knowledge_schema.sql` to create a minimal disposable schema and then applies selected feature migrations. This is useful for feature-level SQL regression tests, but it is not a replay of the canonical seven-migration baseline and must not be represented as proof that the production database can be rebuilt from Git.

The current release requirement is therefore 7 exact baseline SQL files recovered + 39 current feature SQL files reviewed/replayed in timestamp order (46 total source migrations for a clean reconstruction, subject to any newly added migrations). The branch now includes `20261130120000_dang_durable_run_identity.sql`; it is a feature migration and has not been applied to the canonical project. Until the exact baseline source chain is complete and verified, canonical deployment remains blocked.

## Baseline gate hardening — 2026-11-30

CI behavior note (2026-11-30): the Python Quality workflow reports missing baseline sources in non-strict mode so the diagnostic does not force every feature-test run to fail before its test results can be evaluated. This is not a release waiver. The strict command `python scripts/check_migration_baseline.py --strict` remains a required pre-deployment gate, and canonical database migration remains blocked until all seven exact source files are recovered and replayed on a disposable project.

The strict baseline source check now rejects zero-byte SQL placeholders as missing canonical sources. A filename-only or empty-file placeholder cannot satisfy the source-of-truth gate. A regression test covers this case. This does not recover the seven missing SQL bodies and does not change the deployment block; exact original migration sources are still required.


## Full branch-source audit — 2026-11-30

A read-only GitHub branch audit checked the migration directory on all 11 non-main branches currently listed by the repository. None contains any of the seven canonical baseline filenames/versions listed above. The main branch has no `supabase/migrations` directory and is still the initial empty baseline. The non-main branches each contain feature migration files, but no exact source for the seven applied baseline migrations.

This closes the repository-branch search path: creating empty placeholders, copying feature migrations, or reconstructing baseline SQL from the current live catalog would not satisfy the source-recovery requirement.

### Accepted recovery sources

The seven files must now be obtained from one of these authoritative sources:
1. The original development machine or original project workspace where the migrations were authored.
2. A verified backup/export of the original migration source files, with filenames and version identifiers preserved.
3. An owner-approved source-control repository or archive that can establish provenance and integrity.

A live schema dump may be used for a separate schema-diff/reconciliation exercise, but it must not be relabeled as the original migration history. Until authoritative source files are recovered, no clean-rebuild claim or canonical deployment is permitted.


## Phase 146 migration inventory update — 2026-11-30

A fresh recursive tree inventory of `feature/backend-architecture-alignment`
found 39 timestamped feature migration files. Together with the seven applied
canonical baseline migrations whose SQL source bodies remain missing, the clean
reconstruction requirement is now 46 source migrations.

The newest feature migration is
`20261130120000_dang_durable_run_identity.sql`. Its disposable PostgreSQL
regression test is `supabase/tests/durable_run_identity.sql`. Both are committed
to the feature branch and included in the Python Quality workflow after the
existing run-step lease tests. Neither has been executed successfully by CI at
the time of this update. This inventory does not change the read-only status of
the canonical Supabase project or authorize production DDL.

## Phase 160 — Durable-run canonical schema re-audit (2026-11-30)

A fresh read-only catalog inspection was performed against the exact canonical project reference recorded above. No DDL, RPC mutation, row write, or migration was executed.

### Live migration ledger

The canonical migration ledger still contains exactly the seven applied baseline versions recorded in docs/database/baseline-migrations.json. No feature migration beginning at 20261126180000 is recorded as applied.

### Live run schema

- public.agent_runs exists with id uuid, organization_id uuid, nullable agent_id/user_id, request_id text, status text, summaries/model/usage/error/metadata/timestamps.
- Unique key: (organization_id, request_id); primary key: id.
- Current status CHECK: queued, running, succeeded, blocked, failed, cancelled.
- request_fingerprint is absent.
- public.agent_run_steps and public.agent_run_leases are absent.
- No public RPCs named create_or_get_agent_run, claim_agent_run, renew_agent_run_lease, release_agent_run_lease, complete_agent_run, record_agent_run_step, or get_agent_run_resume_state were found.
- The live agent_runs status CHECK is already compatible with Phase 159 terminal values. Missing blockers are additive identity, lease, step and checkpoint contracts—not terminal status vocabulary.
- The status-count query returned no agent_runs rows at audit time.

### RLS and audit boundary

- The live agent_runs SELECT policy allows the run owner or owner/admin/manager in the same organization.
- The live audit_events SELECT policy is restricted to owner/admin/manager.
- No client INSERT/UPDATE policy was observed for either table in pg_policies; do not infer write access from the SELECT policies.
- The feature migration 20261126180000 adds the composite (organization_id,id) unique key required by subsequent step/lease composite foreign keys.

### Integration decision

AgentCore remains disconnected from DurableRunCoordinator. The ordered feature migration chain must first be replayed against the exact seven authoritative baseline sources on a disposable PostgreSQL database, and its tests must pass on a functioning runner. The feature migrations are source-only and must not be applied to the canonical project without explicit owner approval.

The canonical baseline source files remain absent from this repository. Recover those exact seven files from the original workspace or a verified source archive; do not synthesize replacements from this catalog output. GitHub Actions still has no verified successful test/SQL run for the current head.

This audit was read-only. The canonical project, production data, migration ledger, RLS policies and live functions were not changed.
### CI status for the Phase 160 documentation commit

- Python Quality run 46490786450, Squid Egress Proxy Runtime run 46490786434, and Google Play RTDN Ordering SQL run 46490770883 all completed as failures.
- GitHub job records returned steps=null for all three jobs. No checkout, lint, Python test, SQL migration replay, or SQL integration test is proven to have executed.
- This CI result does not establish a source-code failure; it establishes that validation remains unavailable. Do not mark tests green or merge on this evidence.
## Phase 161 — Historical source recovery search (2026-11-30)

### Search performed

- Rechecked all nine accessible repository branches, including `main`, `integration/dang-backend-safe-consolidation-2026-11-29`, `feature/dang-core-google-audio-integration`, `feature/tool-execution-core`, and `feature/google-rag-ingestion-completion`; none contains any of the seven exact historical baseline SQL filenames.
- Queried GitHub commit history by all three distinctive baseline migration names; no historical source commits were returned.
- Reviewed PRs #1, #4, #6 and #7 for changed SQL files and baseline references. PR #1 contains a 209 KB read-only catalog snapshot and a 41 KB generated schema candidate dated 2026-11-28, but both explicitly identify themselves as a current-schema reconstruction, not the seven historical migrations.
- PR #1 documents a successful disposable PostgreSQL 17/pgvector run (run 440, commit `946ea98060a2c221679abd0e1f8034bafdf9394a`) that restored the generated candidate, applied two additive knowledge migrations, and passed its SQL contract and full test pipeline. This is useful disposable-schema evidence only; it does not recover or validate the historical migration sequence.
- The live canonical migration ledger was re-read and still contains exactly the same seven applied versions. The canonical project is healthy and has no Supabase development branches.

### Safe conclusion

The original seven migration SQL files have not been recovered from accessible Git branches or PR history. The generated candidate may be used only as a clearly labelled disposable test fixture after its security omissions are reviewed. It must never be renamed to the historical migration filenames, inserted into the production migration ledger, or applied to the canonical project as if it were the original chain.

### Phase 161 outcome

Historical-source recovery is blocked on the external authoritative source (original workspace, verified backup, or archived source control). No new DDL, migration, production data write, or Supabase branch was created. The existing strict migration-baseline gate remains the correct fail-closed release control.
### Latest-head CI evidence — Phase 161

- For head `d21e0063df1d6346dbe54b9c6f40a3e9fa4d4e0c`, Python Quality run `46491771580`, Squid Egress Proxy Runtime run `46491771586`, and Google Play RTDN Ordering SQL run `46491758851` completed as failures with job `steps: null`.
- No checkout, test, lint, or SQL migration replay is proven to have started. The current CI runner problem remains unresolved; do not treat this as a source test failure or a passing validation.
## Phase 162 — Reconstructed-baseline rejection guard (2026-11-30)

### Disposable candidate review

- Reviewed PR #1's candidate `supabase/baseline/generated-candidate-2026-11-28.sql` (SHA `f816a3dc0a2749d3ca36218f091f7e01c13116eb`) and catalog snapshot `catalog-snapshot-2026-11-28.json` (SHA `a22a65eea05f46a27a25ab9722d9456987411064`).
- The snapshot is explicitly catalog-only: no customer rows, auth users, Storage objects, secrets, project settings, or Edge Function source.
- The candidate contains 14 public tables and 48 RLS policies, but intentionally omits table grants and ALTER DEFAULT PRIVILEGES. It documents that the live project has TRUNCATE grants to anon/authenticated and warns not to replay them blindly.
- Candidate inspection confirms it is not a complete, approved, historically faithful baseline. It must not be copied or renamed into one of the seven applied migration filenames.

### Code hardening

- Hardened `apps/api/src/dang/database/migration_baseline.py`: a baseline source is now rejected if its opening 20 lines identify it as a generated schema baseline candidate, not a historical migration, or not approved for direct production application.
- Added regression tests proving a reconstructed candidate cannot satisfy a missing historical baseline entry and a normal SQL migration source is not rejected by that marker guard.
- Existing strict manifest gate remains fail-closed and still requires the exact seven canonical baseline filenames.

### CI retry evidence

- Manually retried Python Quality run `46491771580`; attempt 2 also failed before any steps (`steps: []`).
- The retried job has no retrievable log blob (`BlobNotFound`). This confirms the runner issue persists and does not provide evidence of a Python source/test failure.
- No local test execution is claimed; this environment still cannot clone the repository and CI has not started its test steps.

### Outcome

The release guard is stronger against accidentally promoting a reconstructed candidate as a historical migration. Historical source recovery and CI runner allocation remain open. No production schema, data, migration ledger, deployment, or integration was changed.
### Latest-head workflow status — Phase 162 commit

- Python Quality run `46492692002`, Squid Egress Proxy Runtime run `46492692063`, and Google Play RTDN Ordering SQL run `46492677079` all completed as failures for head `029467fe472950666daa0c1141cbe25fbaa8fb29`.
- The corresponding job step lists are empty (`steps: []`); no checkout, Python test, lint, PostgreSQL bootstrap, SQL replay, or Squid runtime probe is shown as executed.
- The GitHub job-log endpoint returned `BlobNotFound` on the prior retry. Root cause remains unconfirmed because account Actions settings and billing controls are not exposed by the available repository read endpoints.
## Phase 163 — Atomic suspension and non-claimable waiting states (2026-11-30)

### Defect identified

The prior suspension sequence saved a Harness checkpoint and then called `release_agent_run_lease`, but left `agent_runs.status = 'running'`. The existing `claim_agent_run` RPC explicitly accepts both `queued` and `running`; after release expires the lease, another worker could immediately reclaim the suspended run without an explicit user/approval resume decision.

### Implemented source changes

- Added `20261130140000_dang_durable_run_atomic_suspension.sql`.
- Added `public.agent_run_checkpoints`, scoped by `(organization_id, run_id)`, with actor/request identity, monotonic checkpoint version, JSON snapshot, RLS enabled, and direct access restricted to `service_role`.
- Extended the `agent_runs.status` CHECK constraint with `waiting_for_approval`, `waiting_for_user`, and `paused`. The claim RPC remains limited to `queued` and `running`.
- Added `suspend_agent_run(...)`, which locks the run then lease (matching existing lock order), validates active membership and actor/request identity, verifies the exact worker/token/expiry, validates snapshot identity and checkpoint version, persists the checkpoint, changes run status to the waiting state, and expires the lease in one transaction.
- Replaced the Python checkpoint-save-then-release sequence with one `DurableRunStore.suspend_run` operation and one Supabase RPC adapter. A rejected/false RPC result fails closed; the coordinator no longer separately releases the lease after a checkpoint write.
- Added Python coordinator and persistence adapter tests for atomic suspension, scope mismatch, missing checkpoint version, RPC contract mismatch, and the guarantee that `begin()` cannot reclaim a suspended waiting run.
- Added disposable PostgreSQL SQL coverage for successful suspension, non-claimability after suspension, stale fencing-token rejection, and checkpoint-version-gap rejection. Added the migration and SQL test to the Python Quality workflow after the terminal lifecycle migration.

### Validation status

- Source files and workflow were committed, but tests have not been executed in this environment.
- Latest-head Python Quality run `46493717059`, Squid Egress Proxy Runtime run `46493717138`, and Google Play RTDN Ordering SQL run `46493717037` all failed with empty step lists (`steps: []`). The migration and SQL test therefore have not been exercised by CI.
- This migration is source-only and depends on the verified canonical `agent_runs` columns/status constraint plus the preceding feature migration that creates `agent_run_leases` and the composite `(organization_id,id)` key. It has not been applied to the canonical Supabase project.

### Remaining lifecycle gate

Suspension is now designed to leave the run non-claimable. Resume remains intentionally unimplemented: it must authenticate the actor, validate organization membership and exact checkpoint version, require an idempotency key, acquire a fresh fencing token, record an audit event, and only then transition the run back to `running`. No generic claim may resume a waiting run.
## Phase 164 — Authenticated idempotent durable resume (2026-11-30)

### Implemented source changes

- Added `20261130150000_dang_durable_run_atomic_resume.sql` and the service-role-only `agent_run_resume_requests` idempotency table.
- Added `resume_agent_run(...)`: serializes tenant/idempotency keys, locks the run, checks the exact actor and active organization membership, accepts only `waiting_for_user` and `paused`, validates checkpoint and Harness snapshot versions, rotates to a fresh lease token, restores the snapshot/run to `running`, stores the idempotency result, and appends one `agent_run.resumed` audit event in the same transaction.
- Replays with the same key and identical identity/version/worker return the same still-active fencing token; changed parameters or expired/replaced leases fail closed. Generic resume explicitly excludes `waiting_for_approval`.
- Added the Python Supabase persistence adapter and coordinator method. The actor must match the run owner and be supplied from verified server authentication context; the database independently checks active membership and ownership.
- Added coordinator and adapter regression tests plus disposable PostgreSQL SQL coverage for fresh fencing, version advancement, idempotent replay, audit uniqueness, stale-version rejection, foreign-actor rejection, and approval-gate separation.
- Added the resume migration and SQL test to `.github/workflows/python-quality.yml` after the atomic suspension migration.
- Updated `docs/architecture/DURABLE_RUN_IDENTITY.md` with the complete suspend/resume contract.

### Validation and deployment status

- Source changes and tests are committed, but no test result is claimed as passing; GitHub Actions jobs continue to fail before any steps are executed.
- The migration is source-only and unapplied to the canonical project `xxcofgrqofonjqrckkze`. No Production data, schema, migration ledger, deployment, or external provider was changed.
- AgentCore remains disconnected. The next gate is successful ordered replay of the full feature migration chain on a disposable PostgreSQL database, followed by CI test results and a review of approval-specific resume before integration.
### Phase 164 follow-up hardening

- The resume RPC now returns the exact restored Harness snapshot on both initial success and idempotent replay. The coordinator validates tenant/run/actor/request identity, running state, and the incremented snapshot version before exposing the new lease to an execution caller.
- Idempotent replay rechecks active organization membership and actor ownership, so a retry cannot continue after the actor has been suspended.
- Expanded SQL coverage to reject stale snapshot versions and foreign actors while asserting the suspended run and expired lease remain unchanged.
- The migration remains unapplied and these expanded tests remain unexecuted until a working CI runner is available.
### Phase 163 follow-up — Monotonic Harness snapshot revision

- Hardened `suspend_agent_run` to require a numeric Harness snapshot version. On the first checkpoint it must be at least 1; on later suspensions it must be strictly greater than the previously persisted snapshot version, in addition to the checkpoint-version fence.
- Updated the disposable SQL fixture snapshots to include Harness versions and added a Python coordinator test proving an unversioned snapshot is rejected before the persistence RPC.
- Removed a duplicated trailing SQL fragment discovered during source review; the suspension migration now contains exactly one transaction and one RPC definition.
### Phase 164 follow-up — Complete resume idempotency binding

- Resume idempotency now binds the requested lease duration as well as tenant/run/actor/request, worker, checkpoint version, and snapshot version. Reusing a key with a different lease duration is rejected.
- Snapshot JSON comparisons use null-safe `IS DISTINCT FROM`, so missing `state` or version fields cannot pass the resume checks.
- The SQL regression fixture now tests lease-duration key reuse, stale snapshot versions, foreign actors, and replay after membership suspension.
### Phase 164 follow-up — Idempotent retry after status reload

- The coordinator now allows a `running` record to reach the resume RPC when an idempotency key is supplied. This supports a retry after the caller reloads the run row following a lost response; the database checks the existing idempotency record before considering a new waiting-state transition.
- Added a regression test that resumes once, reloads the run as `running`, and confirms the same key returns the same still-active fencing token rather than being rejected by the Python status pre-check.
## Phase 165 — Approval-gated durable resume boundary (2026-11-30)

Read-only source audit confirmed the existing approval system already enforces a separate gate: the decision RPC derives the approver from `auth.uid()`, requires owner/admin/manager role, rejects self-approval, and only decides pending unexpired approvals. Exact tool arguments are stored in a service-role-only `approval_execution_payloads` table. The approved-snapshot RPC checks tenant, approval ID, requester, tool key/version, payload fingerprint, approved status, expiry, and distinct approver. ToolDispatcher recomputes the fingerprint and requires an exact snapshot match before dispatch.

The generic Durable Run resume RPC intentionally excludes `waiting_for_approval`.

### Remaining integration gap

- AgentCore returns `awaiting_approval` and a Harness snapshot, but the foreground path does not yet persist a durable run/checkpoint or the approval ID into the checkpoint's plan envelope.
- The existing `AgentResumeEnvelope` refuses approval-gated steps until the approval gate is satisfied, but it remains a source-level serialization contract and is not yet embedded in Harness checkpoints by AgentCore.
- An approval-specific resume RPC would be premature until the exact pending step, plan envelope, approval ID, tenant/actor/request identity, tool version, payload fingerprint, and original idempotency key are persisted together.

### Decision

Do not add an approval-specific resume RPC or wire AgentCore yet. Before that integration, persist the plan envelope and pending step; then require a currently valid approval, exact approved execution snapshot, fresh run fencing token, atomic run/checkpoint transition, original tool idempotency key, and an audit event linking approver, approval, run, and resumed worker.

Source contract and next gate are documented in `docs/architecture/PHASE_165_APPROVAL_DURABLE_RESUME_GATE_2026-11-30.md`. This phase was read-only apart from documentation; no production database, migration ledger, data, worker, deployment, or external integration was changed.
## Phase 166 — Dedicated ordered Durable Run PostgreSQL replay workflow (2026-11-30)

- Added `.github/workflows/durable-run-postgres.yml`, a dedicated PostgreSQL 17 + pgvector disposable integration workflow.
- The workflow bootstraps the documented disposable fixture and applies the exact tracked Durable Run dependency migrations in numeric timestamp order: tool execution/approval, idempotency fencing, run-step persistence/workflow references, atomic leases, recovery discovery, lease fencing, operation ledger/status, run-step takeover, durable identity, terminal lifecycle, atomic suspension, and idempotent resume.
- After the migration chain it executes the run-step fencing, durable identity, terminal lifecycle, atomic suspension, atomic resume, and operation-ledger SQL contract tests.
- The workflow is triggered by relevant file changes on the active feature branch, pull requests targeting main, and manual dispatch.
- This dedicated workflow validates only the tracked feature dependency chain against the explicitly disposable bootstrap fixture. It does not replace the seven missing historical baseline SQL files and does not authorize a canonical database migration.
- CI runner allocation is still failing before steps in the existing workflows; this new workflow has not yet produced a confirmed successful run.
### Phase 166 CI allocation result

- Dedicated workflow run `46497319593` for head `ed649de950cc784227efc249744da47379955fcf` completed as failure with an empty job step list (`steps: []`). The GitHub job record shows no executed steps; the ordered migration chain and SQL contract suite did not start.
- The existing Python Quality and Squid workflows on the same head also failed before steps. The dedicated workflow's source is registered by GitHub, but runner allocation/step startup remains unverified.
- Manually retried dedicated workflow run `46497319593`; attempt 2 also completed as failure with `steps: []` and no runner assignment. This confirms retry alone does not resolve the allocation problem. No SQL migration or test step executed.

## Phase 203 current-branch inventory correction — 2026-12-01

A direct GitHub contents listing of `supabase/migrations` on
`feature/backend-architecture-alignment` returned 44 entries: 43 timestamped
SQL migration files and this README. The Python Quality workflow references all
43 SQL migration files exactly once. The older README count of 33 and the
Phase 146 / later reconciliation count of 39 are historical inventory snapshots
and are stale for the current branch head.

The current feature-migration count is therefore **43**, not 33 or 39. Combined
with the seven applied canonical baseline versions whose exact SQL source files
remain missing, a clean reconstruction currently requires 50 source migration
files (7 authoritative baseline + 43 tracked feature SQL migrations).

This is a repository-tree count only. It does not imply that all 43 feature
migrations are applied to the canonical project, nor does it replace the seven
missing historical SQL bodies. The canonical deployment block remains in force.


## Phase 205 current-branch inventory update — 2026-12-01

The conversation receipt-integrity follow-up adds
`20261201090000_dang_conversation_receipt_integrity.sql`. The current branch
now contains **44 timestamped feature SQL migrations** plus the seven missing
authoritative baseline SQL sources, for **51 source migrations** required for a
complete reconstruction. The Python Quality workflow now includes this new
migration in sequence after conversation creation idempotency and before the
conversation SQL contract test. This remains source-only and is not applied to
the canonical Supabase project.


## Phase 206 current-branch inventory update — 2026-12-01

The trusted assistant-message write boundary adds
`20261201100000_dang_conversation_assistant_trust_boundary.sql`. The current
branch now contains **45 timestamped feature SQL migrations** plus the seven
missing authoritative baseline SQL sources, for **52 source migrations**
required for a complete reconstruction. The Python Quality workflow applies
the new migration after the conversation receipt-integrity migration and runs
the updated conversation SQL contract test. This is source-only; the canonical
Supabase project remains unchanged.


## Phase 206 current-branch inventory update — 2026-12-01

The trusted assistant-message write boundary adds
`20261201100000_dang_conversation_assistant_trust_boundary.sql`. The current
branch now contains **46 timestamped feature SQL migrations** plus the seven
missing authoritative baseline SQL sources, for **53 source migrations**
required for a complete reconstruction. The Python Quality workflow applies
the new migration after the conversation receipt-integrity migration and runs
the updated conversation SQL contract test. This remains source-only and is
not applied to the canonical Supabase project.


## Phase 208 current-branch inventory update — 2026-12-01

Added `20261201110000_dang_billing_trusted_usage_and_rtdn_status.sql`.
The branch now contains **47 timestamped feature SQL migrations** plus the
seven missing authoritative baseline SQL sources, for **54 source migrations**
required for a complete reconstruction. The new migration revokes the
authenticated usage-metering RPC grant, restricts it to service_role, and
normalizes the Google Play RTDN status to `canceled`. This remains source-only;
it has not been applied to the canonical Supabase project.


## Phase 209 inventory reconciliation — 2026-12-01

A fresh GitHub directory listing of `supabase/migrations/` on the current
feature branch returned **46 timestamped SQL migration files**, including
`20261201110000_dang_billing_trusted_usage_and_rtdn_status.sql`. The previous
Phase 208 count of 47 was an arithmetic overcount and is corrected here and in
the Phase 208 report. Seven authoritative baseline SQL sources remain missing,
so the current full-source reconstruction count is **53 files**, not 54.


## Phase 210 inventory reconciliation — 2026-12-01

The account-deletion identity redaction migration
`20261201120000_dang_account_deletion_identity_redaction.sql` is the 47th
timestamped feature migration. Seven authoritative baseline SQL sources remain
missing. Complete source reconstruction therefore requires 54 migration files.



## Phase 211 — Legacy baseline history retired from active development (2026-12-02)

### Decision

The seven previously applied canonical migration records are retained in
`docs/database/baseline-migrations.json` under `legacy_applied_history`
for audit and provenance only. They are no longer an active development
baseline and are excluded from active source-inventory validation.

The active manifest now has a separate `active_baseline` list. It is
currently empty because a new authoritative clean-install baseline has not
yet been designed, reviewed, and replay-tested. The reconstructed catalog
candidate remains disposable-only and is not promoted to that role.

### Gate behavior

- Normal Python Quality reporting validates active migration filenames and
  reports legacy history as audit-only; missing legacy SQL files do not block
  ordinary feature development.
- The strict release gate remains fail-closed until a new deployment baseline
  is explicitly marked ready and all active baseline sources exist.
- This change does not declare the database rebuildable from zero and does not
  authorize applying any migration to the canonical Supabase project.
- The canonical migration ledger and the seven historical records remain
  untouched.

### Safety boundary

This change affects repository policy and CI diagnostics only. It does not
delete or rewrite historical SQL, alter Supabase schema/data, change the
canonical migration ledger, activate workers, deploy services, or merge the PR.


## Current development policy — legacy history is audit-only

This section supersedes earlier recommendations in this historical reconciliation record that required recovery of the seven original SQL bodies as a prerequisite for future development. The owner has chosen a new, independent development lineage.

- The seven versions listed above remain recorded in the canonical database migration history for audit and provenance only.
- They are excluded from the active development manifest, active source validation, new-install baseline, and future feature-migration dependency chain.
- No future application release or clean-install process may depend on replaying these seven missing SQL files.
- A new authoritative clean-install baseline must be designed from the approved current application contracts, with complete schema, constraints, indexes, functions, triggers, grants, default privileges, RLS, and storage policies. It must be validated independently on disposable PostgreSQL 17 before it can be considered ready.
- The existing reconstructed catalog candidate remains non-authoritative and disposable-only; it is not promoted to the new baseline.
- This policy does not delete or rewrite rows in the canonical migration history and does not authorize applying migrations to the canonical project.

The prior sections remain as historical evidence of the original source-recovery investigation. Where they describe the former deployment prerequisite, this current policy governs the new development lineage. Canonical deployment still requires separate explicit approval.
