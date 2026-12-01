# Phase 133 — Tenant-Scoped Python Tool Registry

Status: Superseded by the Python-native execution decision dated 2026-12-01.

The active registry reads enabled tool definitions using an organization-scoped query. Missing provider configuration defaults to `local`. Only `local`, `api`, and `mcp` are accepted. API and MCP require a trusted server-side target reference; local execution uses explicit Python callable registration.

The registry no longer performs a secondary workflow-registry lookup. Historical schema fields are not interpreted as executable targets.

Current contracts:
- `docs/architecture/ADR_PYTHON_NATIVE_EXECUTION_NO_LOW_CODE_2026-12-01.md`
- `docs/architecture/supabase-registry.md`
- `docs/architecture/tool-execution.md`
