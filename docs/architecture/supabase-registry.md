# Supabase Tool Registry Adapter

## Existing Schema Mapping

The adapter reads the existing `public.tool_registry` and `public.workflow_registry` tables. It does not create or alter database objects.

Tool mapping:

- `tool_key` -> `ToolDefinition.tool_id`
- `description` -> `description`
- `is_enabled` -> `enabled`
- `risk_level` -> `risk_level`
- `required_roles` -> `allowed_roles`
- `config.workflow_key` -> workflow registry lookup
- `config.input_schema` -> strict JSON input schema
- `config.version` -> tool version
- `config.approval_required` -> human approval policy

Workflow mapping:

- `workflow_key` -> registered workflow key
- `n8n_workflow_id` -> executor workflow identifier
- `is_enabled` -> execution allowlist
- `risk_level` -> workflow risk ceiling

## Security

The server-side secret key bypasses RLS. It must never be exposed to the browser or model. The adapter therefore enforces an explicit organization filter on every read and requires the organization identifier to originate from the trusted authenticated execution context.

The production deployment must additionally use a restricted database role or an RLS-preserving user JWT where practical. This adapter is a backend-only privileged integration and must not be treated as a user-facing database client.

## Required Registry Data

A tool row must contain a JSON object in `config` with `workflow_key` and `input_schema`. The linked workflow must be enabled and have a non-empty `n8n_workflow_id`. Missing or disabled workflow mappings fail closed.

No live registry rows are inserted by this change. Existing tables were empty during the read-only schema audit.
