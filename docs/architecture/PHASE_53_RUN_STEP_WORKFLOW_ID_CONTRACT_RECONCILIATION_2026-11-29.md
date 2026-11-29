# Phase 53 — Run-Step Workflow ID Contract Reconciliation

## Status: source-only contract fix; no database or runtime deployment

### Finding

The FastAPI persistence adapter already sent `p_workflow_id` to `record_agent_run_step`, and the recovery handler later required each persisted step to contain `workflow_id`. However, the source migration that defined the RPC did not declare that argument, did not add a `workflow_id` column, and did not return the field from `get_agent_run_resume_state`.

This was a concrete adapter/RPC/schema contract mismatch: PostgREST RPC calls could fail on the unexpected argument, and recovery could not reliably reconstruct the workflow identifier required by the n8n observer.

### Source changes

- Added nullable `workflow_id` to `public.agent_run_steps` in the source migration.
- Added bounded `p_workflow_id` argument validation (1–128 characters when present).
- Added workflow ID to INSERT and conflict-update behavior, preserving an existing value when an update omits it.
- Returned `workflow_id` in the resume-state JSON consumed by the recovery coordinator and action handler.
- Updated the explicit function privilege signatures for the additional text argument.
- Extended the persistence adapter test to assert the workflow ID is sent.
- Added a source-contract regression test tying the SQL RPC signature, persistence adapter, upsert, and resume-state projection together.

### Safety boundary

- Changes are on the integration branch only.
- The migration remains source-only and has not been applied to any Supabase project.
- No live database, migration ledger, RLS policy, data, n8n workflow, Cloudflare Worker, secret, scheduler, or deployment was changed.
- Tests and PostgreSQL migration execution have not yet been run.
- This change does not resolve the missing canonical baseline SQL sources documented in Phase 49; migration order and full schema compatibility remain blocked pending source recovery and disposable-database validation.
