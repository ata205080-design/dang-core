# Phase 193 — Python Tool Execution Contract and Canonical Schema Gap Audit

Date: 2026-12-01
Audited source ref: `0292fea9b169bbb1874abfabe88333c84933def7`
Canonical Supabase project: `xxcofgrqofonjqrckkze`
Scope: read-only source and database catalog/data inspection. No application, schema, data, grant, migration, or deployment changes.

## Executive findings

### 1. Workflow-shaped fields are part of the active Python tool contract

Direct source inspection confirms these fields are not limited to an unused persistence adapter:

- `ToolDefinition` in `apps/api/src/dang/tools/contracts.py` defines `execution_provider` (`local/api/mcp`), `execution_target_ref`, and optional `workflow_id`.
- `ToolDispatcher.accept_operation()` includes `execution_provider`, `workflow_id`, and optional `execution_target_ref` in the durable operation payload and approval fingerprint.
- `ToolDispatcher.dispatch()` includes the same provider/workflow identifiers in the canonical idempotency fingerprint and executor payload.
- `ToolExecutionResult` exposes `workflow_execution_id`.
- `SupabaseExecutionPersistence.record_run_step()` accepts `workflow_id` and sends `p_workflow_id` to `record_agent_run_step`.

This is a live compatibility contract in source, not proof that an n8n runtime is active. The user's approved architecture requires Python-native execution and forbids n8n/Make/Zapier adapters or optional runtime paths. The current generic `execution_provider` values local/api/mcp may remain valid if implemented by Python executors; the workflow-specific fields need a compatibility-safe retirement plan.

### 2. Canonical database has no durable step table in its current public base-table inventory

Read-only catalog inventory of public base tables returned:
`agent_runs, agents, audit_events, conversations, departments, knowledge_chunks, knowledge_documents, messages, organization_members, organizations, profiles, tool_registry, user_settings, workflow_registry`.

No `agent_run_steps` or similarly named run-step base table was present in that inventory. The Python adapter calls `record_agent_run_step` and `get_agent_run_resume_state`; their canonical database backing therefore has not been demonstrated by this inventory. This is a material implementation/integration gap, not proof that the RPC functions do not exist. Further catalog inspection of function definitions and schemas is required before any Durable Run wiring.

### 3. Workflow registry and tool registry are empty, but schema residue remains

Canonical read-only count:
- `workflow_registry`: 0 rows; 0 non-null `n8n_workflow_id` values.
- `tool_registry`: 0 rows; 0 configs containing workflow/n8n terms by the bounded text check.

The `workflow_registry` table still has `n8n_workflow_id` and `credential_ref` columns, alongside workflow-named metadata. These empty rows reduce immediate data migration risk, but do not justify dropping the table before checking foreign keys, views, functions, grants, application consumers, and historical migrations.

### 4. Approval and idempotency fingerprints depend on execution identity

The dispatcher includes execution provider and workflow identity in canonical operation payloads and approval fingerprints. Removing or renaming those fields changes the semantic fingerprint and can invalidate replay/approval bindings. Any migration must:
- define a versioned canonical execution identity schema;
- preserve old replay interpretation for existing operation/approval records;
- reject ambiguous or mismatched historical payloads fail-closed;
- update all Python tests, RPC contracts, fixtures, and SQL constraints together;
- prove no duplicate external side effects during transition.

## Phase 192 follow-up: Audit table privilege issue

Previously observed on canonical `public.audit_events`:
- RLS enabled, but not FORCE RLS.
- `authenticated` has table-level DELETE, UPDATE, INSERT, TRUNCATE, REFERENCES, and TRIGGER grants.
- Only a SELECT RLS policy was observed.
- No non-internal trigger was observed.

Most urgent remediation target remains revoking direct mutation and TRUNCATE from `authenticated`, while preserving narrowly scoped server-side append semantics and tenant-scoped read policy. No changes were made.

## Required next steps

1. Inspect catalog definitions for `record_agent_run_step`, `get_agent_run_resume_state`, their underlying relations, grants, and search_path/security-definer posture.
2. Trace all references to `workflow_id`, `workflow_execution_id`, `execution_provider`, and `execution_target_ref` across source, tests, SQL migrations, RPCs, and docs using a complete repository checkout/search (GitHub code search is not indexed for this feature ref and is not sufficient).
3. Design a versioned Python-native executor identity contract and compatibility strategy; do not remove fields until the trace is complete.
4. Prepare audit_events privilege-remediation SQL and disposable PostgreSQL 17 regression tests only.
5. Recover the seven original baseline SQL migrations and verify provenance before any production schema change.

## Release and safety gates

- The seven historical baseline SQL sources remain a release blocker; do not reconstruct them from a schema snapshot.
- Do not apply any migration or DDL to canonical Supabase.
- Do not wire AgentCore to Durable Run until required database/runtime and approval-resume tests pass.
- Keep PR #7 open, Draft, unmerged, and based on `feature/dang-core-google-audio-integration`.
- No merge, deploy, migration, production write, or integration activation was performed for this audit.
