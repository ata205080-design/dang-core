# Supabase Tool Registry Adapter

## Current registry boundary

The backend reads enabled tool definitions from the tenant-scoped `public.tool_registry` table. Every lookup is filtered by the authenticated organization ID. The registry does not resolve execution through a second workflow table.

## Tool mapping

- `tool_key` -> `ToolDefinition.tool_id`
- `description` -> `description`
- `is_enabled` -> `enabled`
- `risk_level` -> `risk_level`
- `required_roles` -> `allowed_roles`
- `config.execution_provider` -> execution provider; defaults to `local`
- `config.execution_target_ref` -> server-resolved target reference for API/MCP providers
- `config.input_schema` -> strict JSON input schema
- `config.output_schema` -> optional strict JSON output schema
- `config.version` -> tool version
- `config.approval_required` -> human approval policy

## Provider rules

Only `local`, `api`, and `mcp` are accepted.

- Local tools are resolved only from explicit server-code registrations and cannot carry a remote target reference.
- API and MCP tools require a non-empty target reference. The reference is resolved from trusted server-side configuration and secrets.
- Endpoint URLs, credentials, headers, and arbitrary Python import paths are never accepted from tenant-controlled tool arguments or model output.
- No provider fallback is permitted.

## Security

The server-side Supabase key bypasses RLS. It must never be exposed to the browser or model. Every registry read must be tenant-scoped and the organization identifier must originate from trusted authenticated execution context.

This adapter is backend-only. Do not treat it as a user-facing database client. Any schema change requires exact historical migration sources and a separately reviewed migration plan.

The current implementation reads existing tool rows only; it does not create, update, or delete production registry records.
