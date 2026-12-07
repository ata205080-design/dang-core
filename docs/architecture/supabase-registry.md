# Supabase Tool Registry

`SupabaseToolRegistry` reads enabled tool definitions from `public.tool_registry`, always scoped by `organization_id`.

Each tool config must include:
- `execution_provider`: one of `local`, `api`, or `mcp`
- `execution_target_ref`: a non-empty server-owned reference, at most 128 characters
- `input_schema`: the validated business-argument schema

The registry does not join to `workflow_registry` to resolve execution targets. Role and risk controls remain attached to the tenant-scoped tool definition. Remote endpoint URLs, secrets, and headers are resolved only from trusted server-side configuration.
