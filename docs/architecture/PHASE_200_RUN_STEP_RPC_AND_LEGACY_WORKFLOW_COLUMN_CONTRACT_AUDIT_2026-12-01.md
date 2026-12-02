# Phase 200 — Run-Step RPC and Legacy Workflow Column Contract Audit

Date: 2026-12-01  
Audited PR head: `714d8a935898c647cbdc2ef8aa50de46067d4155`  
Scope: read-only repository source, migration, and test inspection. Documentation-only phase. No database connection, SQL execution, application change, CI rerun, or deployment action was performed.

## 1. Executive result

Phase 199 correctly identified that the Python persistence adapter sends `p_workflow_id`, but its statement that the SQL RPC signature had not yet been located is now resolved at the repository-source level.

The tracked feature migration `20261126233000_dang_run_step_workflow_reference.sql` explicitly:
- adds nullable `public.agent_run_steps.workflow_id text`;
- drops the previous 12-argument `record_agent_run_step` signature;
- creates a replacement 13-argument function with `p_workflow_id text` immediately after `p_tool_key`;
- validates non-null workflow IDs to a maximum length of 128;
- persists the value to `agent_run_steps.workflow_id`;
- returns the field in `get_agent_run_resume_state`.

The Python persistence adapter and regression tests pass the named parameter `p_workflow_id`. Therefore the **repository-defined RPC contract is internally aligned**.

This does **not** prove that the canonical Supabase project currently has this function signature or column. The repository's migration reconciliation records seven historical baseline migrations as applied, while the feature migration set is source-only pending authoritative replay/deployment verification. No live database query was made in this phase.

## 2. Migration sequence and signature evolution

### Earlier run-step recovery migration

`20261126230000_dang_run_step_recovery.sql` defines the prior 12-argument function:
`record_agent_run_step(uuid, uuid, integer, text, text, text, jsonb, jsonb, text, text, uuid, text)`.

Its named arguments include organization, run, step index/type, tool key, status, snapshots, idempotency key, external execution ID, lease token, and error code. It does not include `workflow_id`.

### Workflow-reference migration

`20261126233000_dang_run_step_workflow_reference.sql` adds `workflow_id` and replaces that prior signature with:
`record_agent_run_step(uuid, uuid, integer, text, text, text, text, jsonb, jsonb, text, text, uuid, text)`.

The added text argument is named `p_workflow_id` and appears after `p_tool_key`. The migration's DROP signature matches the prior function's 12 argument types. The replacement function also retains the prior run/tenant existence check and fenced upsert behavior.

The function is `SECURITY DEFINER` with an empty `search_path`; execute is revoked from `public`, `anon`, and `authenticated`, and granted to `service_role`.

## 3. Python-to-SQL alignment

- `SupabaseExecutionPersistence.record_run_step` sends the named RPC parameter `p_workflow_id`.
- `tests/test_run_step_workflow_reference.py` asserts the RPC path ends in `/rpc/record_agent_run_step` and that the request body contains the expected workflow ID.
- `tests/test_supabase_execution_persistence.py` also exercises run-step persistence and RPC request construction.
- The function stores the value and the resume-state function includes it in each step object.

The parameter name, type, placement, and maximum length are aligned between the current Python caller and the latest tracked SQL definition.

## 4. Compatibility and safety implications

1. The earlier 12-argument SQL function and the later 13-argument function are different PostgreSQL function identities. The migration explicitly drops the old signature before creating the new one; do not remove or reorder the parameter independently.
2. PostgREST RPC dispatch uses named argument keys. The Python key `p_workflow_id` must remain aligned with the SQL argument name until a coordinated, versioned migration is approved.
3. `workflow_id` is nullable and is persisted in run-step recovery output. Existing rows can therefore contain null or legacy values; no live data inventory was performed.
4. The upsert uses `coalesce(existing.workflow_id, excluded.workflow_id)`, preserving an already-populated workflow reference rather than overwriting it with a new value.
5. `workflow_execution_id` / `external_execution_id` remains a separate external execution receipt. It must not be conflated with configured `workflow_id`.
6. This SQL run-step field is separate from the durable operation payload/fingerprint contracts audited in Phase 199. A change to one does not authorize changing the other.

## 5. Canonical database status — still unknown

The repository manifest identifies canonical project `xxcofgrqofonjqrckkze` and seven applied baseline migrations. The migration README and reconciliation documentation state that the exact baseline SQL sources are missing and that feature migrations must be treated as source-only until verified.

Consequently this phase does not assert that:
- `20261126230000` or `20261126233000` is present in the canonical migration ledger;
- the canonical database has `agent_run_steps.workflow_id`;
- the live `record_agent_run_step` RPC accepts `p_workflow_id`;
- live grants, RLS, function body, or existing workflow references match repository source.

Those facts require recovery of the seven authoritative baseline SQL files and a controlled, read-only canonical catalog/ledger verification. No database access was attempted here.

## 6. Required next sequence

1. Preserve the current Python/SQL contract; do not remove `workflow_id` or alter the RPC signature.
2. Recover the seven exact baseline SQL files from the original workspace or a verified backup. Do not reconstruct them from schema snapshots.
3. On a disposable PostgreSQL 17 database, replay the exact baseline followed by all feature migrations in timestamp order.
4. Add/confirm SQL-level regression coverage for both function signatures, the migration replacement, null/non-null workflow references, tenant scoping, service-role-only grants, and resume-state serialization.
5. Only after baseline recovery and disposable replay, perform an explicitly authorized read-only canonical migration-ledger/catalog comparison.
6. Plan any eventual legacy-field removal as a separate versioned migration with persisted-record and replay compatibility evidence.

## 7. Phase outcome

- Repository-level Python-to-SQL RPC contract: **verified by source inspection**.
- Canonical deployed RPC/schema contract: **not verified**.
- Historical baseline recovery: **blocked**.
- Application code, SQL files, production database, secrets, Render, Redis, and deployment: **unchanged**.
- PR #7: must remain open, Draft, unmerged, and on its existing base branch.
