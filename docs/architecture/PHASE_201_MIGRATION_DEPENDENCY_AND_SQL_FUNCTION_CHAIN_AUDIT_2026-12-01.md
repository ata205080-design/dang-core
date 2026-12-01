# Phase 201 — Migration Dependency and SQL Function Chain Audit

Date: 2026-12-01  
Audited PR head: `e382f8b9d0b835e84387f848a5387e65ed30fbd3`  
Scope: read-only review of the tracked migration README, execution/approval/run-step/lease/recovery migrations, Durable Run migrations, and baseline manifest/reconciliation. Documentation-only phase.

## 1. Executive result

The repository's migration README states that migration files are ordered by numeric timestamp, that seven canonical baseline migrations are applied but their exact SQL source files are missing, and that all 33 tracked feature migrations are source-only until verified against the canonical migration ledger. The CI bootstrap schema is explicitly a minimal disposable fixture, not a production baseline.

The inspected execution chain has a coherent source-level dependency order:
1. execution persistence creates approval, run-step, and idempotency tables;
2. approval request/decision/inbox and private execution-payload functions build on those tables;
3. idempotency lease fencing replaces the earlier completion RPC contract;
4. run-step recovery adds snapshots, execution receipts, and lease fencing;
5. workflow-reference migration extends the run-step table and RPC with nullable `workflow_id`;
6. atomic run leases add lease rows, claim/renew/release functions, and a trigger guarding run-step writes;
7. recovery candidate query uses agent runs and leases;
8. Durable Run identity, terminal lifecycle, atomic suspension, and atomic resume build on agent runs, organization membership, leases, checkpoints, and audit events.

This is source-level ordering and dependency analysis, not proof of a successful complete clean-database replay.

## 2. Migration sequence inspected

The following 13 files were fetched from the audited PR head and inspected:

- `20261126180000_dang_tool_execution_persistence.sql`
- `20261126183000_dang_approval_request_creation.sql`
- `20261126190000_dang_approval_decisions.sql`
- `20261126200000_dang_approval_inbox.sql`
- `20261126210000_dang_private_approval_execution_payloads.sql`
- `20261126220000_dang_idempotency_lease_fencing.sql`
- `20261126230000_dang_run_step_recovery.sql`
- `20261126233000_dang_run_step_workflow_reference.sql`
- `20261126240000_dang_atomic_run_leases.sql`
- `20261126250000_dang_recovery_candidate_source.sql`
- `20261130120000_dang_durable_run_identity.sql`
- `20261130130000_dang_durable_run_terminal_lifecycle.sql`
- `20261130140000_dang_durable_run_atomic_suspension.sql`
- `20261130150000_dang_durable_run_atomic_resume.sql`

The README currently reports 33 tracked feature migrations total; this focused audit does not claim that every one of those 33 was individually re-audited in this phase.

## 3. Dependency findings

### 3.1 Baseline objects required before feature migrations

The inspected feature migrations reference objects that must be supplied by the missing baseline source chain, including:
- `public.organizations`
- `public.organization_members`
- `public.agent_runs`
- `public.audit_events`
- `auth.users`
- the composite uniqueness/foreign-key contract on `agent_runs` used by execution and checkpoint tables.

The repository reconciliation specifically records that the seven baseline migration versions are present in the canonical migration ledger but their exact SQL bodies are absent from Git. Therefore these prerequisite definitions, constraints, policies, grants, triggers, and helper functions cannot be treated as reproducibly established from this repository today.

### 3.2 Execution persistence and approval chain

`20261126180000` creates `approval_requests`, `agent_run_steps`, and `execution_idempotency`; adds RLS and grants; defines reservation/completion idempotency RPCs.

Subsequent migrations depend on those objects:
- request creation adds a pending-action unique index and `create_approval_request`;
- approval decisions and inbox functions query/update `approval_requests`;
- private approval payload migration creates `approval_execution_payloads`, replaces the request-creation function, and adds an approved-snapshot read function;
- idempotency lease fencing alters `execution_idempotency` and replaces the completion RPC signature.

The replacement RPC signatures and grants must be validated on a full migration replay, not inferred from isolated Python tests.

### 3.3 Run-step, lease, and recovery chain

- `20261126230000` adds run-step snapshots, idempotency key, external execution ID, lease token, update timestamp, and the 12-argument `record_agent_run_step` function.
- `20261126233000` adds nullable `agent_run_steps.workflow_id`, drops the earlier 12-argument function, and defines the 13-argument form with `p_workflow_id`. It includes that field in resume-state serialization.
- `20261126240000` creates `agent_run_leases`, claim/renew/release RPCs, and a trigger function `private.enforce_agent_run_step_lease()` attached to `agent_run_steps`. This depends on the earlier `agent_run_steps.lease_token` column and the `agent_runs` tenant/run identity.
- `20261126250000` defines `list_recoverable_agent_runs` by joining `agent_runs` to `agent_run_leases`.

The inspected ordering is consistent with those source dependencies. The trigger's behavior, function ownership, security-definer execution context, and grants still require complete-chain SQL tests and staging catalog comparison.

### 3.4 Durable Run chain

- Durable identity alters `agent_runs` and defines `create_or_get_agent_run`, including an `organization_members` membership check.
- Terminal lifecycle defines `complete_agent_run` and updates the run/lease lifecycle.
- Atomic suspension adds/updates run state constraints, creates `agent_run_checkpoints`, and defines `suspend_agent_run` using run, membership, lease, and checkpoint state.
- Atomic resume creates `agent_run_resume_requests` and defines `resume_agent_run`, referencing runs, checkpoints, leases, organization membership, and `audit_events`.

This makes the exact baseline definitions of `organization_members`, `agent_runs`, and `audit_events` especially important. A minimal fixture or feature-only replay cannot substitute for them.

## 4. Security and migration-contract observations

- The inspected security-definer RPCs generally set an empty `search_path`; execute permissions are explicitly revoked from broad roles and granted to `service_role`.
- Execution and recovery tables enable RLS and restrict direct access; some tables expose only narrowly scoped authenticated reads while service-role access is used for persistence.
- `agent_run_steps` has a lease-enforcement trigger in the atomic lease migration; run-step writes therefore depend on correct lease ownership and the trigger's exact deployed definition.
- Several migrations use `drop function` followed by a new signature. The complete sequence must be replayed in order to verify no stale overload remains and that grants apply to the intended final signature.
- `workflow_id` is part of the current run-step RPC/table compatibility contract. This phase provides no authorization to remove it.

These are source observations, not a substitute for checking effective privileges, RLS policy behavior, trigger state, or actual canonical function definitions.

## 5. Critical release blocker remains unchanged

The seven baseline SQL files remain missing from the repository. The README and reconciliation prohibit synthesizing them from a live schema snapshot. The current manifest identifies the canonical project as `xxcofgrqofonjqrckkze` and records the seven applied version/name pairs.

No database query or mutation was performed in Phase 201. No claim is made that any feature migration is deployed to canonical Supabase. Do not apply feature migrations to canonical until:
1. all seven exact baseline SQL files are recovered from authoritative workspace/version control or verified backup;
2. the full baseline + feature chain is replayed on disposable PostgreSQL 17;
3. staging replay and SQL/security/integration tests pass;
4. canonical migration ledger, function signatures, columns, indexes, policies, triggers, ownership, and grants are compared read-only;
5. the user explicitly authorizes any production migration.

## 6. Next ordered work

1. Finish polling the existing Squid Egress Proxy Runtime workflow for commit `e382f8b9d0b835e84387f848a5387e65ed30fbd3`; do not manually rerun CI.
2. Continue a focused source audit of every tracked feature migration not included in this 14-file execution/Durable Run chain, recording its baseline object dependencies and function replacement/grant effects.
3. Keep baseline recovery as the critical path. Do not create placeholder or reconstructed SQL.
4. After baseline recovery, perform the complete disposable PostgreSQL 17 replay and only then consider a read-only canonical catalog comparison.
5. Keep PR #7 open, Draft, unmerged, with base `feature/dang-core-google-audio-integration`.

## 7. Phase outcome

- Focused migration dependency/order audit: **completed at repository-source level**.
- Full 33-feature-migration audit: **not completed by this phase**.
- Full clean-database replay: **blocked by missing authoritative baseline SQL**.
- Canonical database schema/function verification: **not performed**.
- Production DB, application code, SQL migrations, secrets, Render, Redis, and deployment: **unchanged**.
