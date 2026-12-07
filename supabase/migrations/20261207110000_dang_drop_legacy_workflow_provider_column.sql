-- Remove the unused legacy workflow-provider column from the canonical workflow registry.
-- Read-only preflight on 2026-12-07 confirmed zero rows and no dependent objects.
-- This migration is forward-only; it does not rewrite the seven applied baseline migrations.
begin;

alter table public.workflow_registry
    drop column if exists n8n_workflow_id;

commit;
