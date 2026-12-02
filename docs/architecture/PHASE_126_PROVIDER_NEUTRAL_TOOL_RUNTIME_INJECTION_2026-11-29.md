# Phase 126 — Explicit Python Tool Runtime Injection

Status: Superseded by the Python-native execution decision dated 2026-12-01.

This historical phase introduced explicit dependency injection for trusted tool registries and executors. The active architecture now uses repository-owned Python callables for local execution and tenant-scoped, server-resolved API/MCP targets for remote execution.

The current contract is documented in:
- `docs/architecture/ADR_PYTHON_NATIVE_EXECUTION_NO_LOW_CODE_2026-12-01.md`
- `docs/architecture/tool-execution.md`
- `docs/architecture/supabase-registry.md`

Do not use this phase document as a runtime configuration or compatibility specification.
