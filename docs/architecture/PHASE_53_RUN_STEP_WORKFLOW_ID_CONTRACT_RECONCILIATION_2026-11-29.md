# Phase 53 — Run-Step Workflow ID Contract Reconciliation

## Status: reviewed and corrected in Phase 54; source-only

### Initial finding and correction

The persistence adapter sends `p_workflow_id` to `record_agent_run_step`, and the recovery path requires the workflow reference in the persisted resume-state projection.

The first Phase 53 patch incorrectly placed the workflow column and RPC parameter in the earlier base migration `20261126230000_dang_run_step_recovery.sql`. A later ordered migration, `20261126233000_dang_run_step_workflow_reference.sql`, already owns that schema transition: it adds `workflow_id`, replaces the RPC signature, and returns the workflow reference from the resume-state RPC.

Phase 54 restored the base migration byte-for-byte from its pre-Phase-53 parent revision, keeping the workflow change in its existing follow-up migration. This avoids duplicate column creation and duplicate function definition when replaying the ordered migration chain.

### Retained contract coverage

- The persistence adapter test asserts that `p_workflow_id` is sent.
- A source-contract test now checks the base migration and the correct follow-up migration separately, and compares the follow-up RPC signature/projection with the adapter.
- The follow-up migration now rejects empty workflow IDs as well as IDs longer than 128 characters.
- The upsert preserves an existing workflow ID when an update omits it.

### Safety boundary

- All changes are on the integration branch only.
- No migration was applied to Supabase.
- No canonical database, migration ledger, RLS policy, data, n8n workflow, Cloudflare Worker, secret, scheduler, or deployment was changed.
- Tests and PostgreSQL migration replay have not yet been executed.
- The seven missing canonical baseline SQL sources remain a release gate; they must be recovered from authoritative history or backup, not reconstructed.
