# Phase 138 — Explicit Local Python Tool Registration

Status: Superseded by the Python-native execution decision dated 2026-12-01.

Local tools are registered as explicit server-code callables. Tenant configuration, database rows, and model output cannot cause dynamic imports, arbitrary code evaluation, or selection of untrusted callables. Local execution can run without remote API/MCP target catalogs.

Current contracts:
- `docs/architecture/ADR_PYTHON_NATIVE_EXECUTION_NO_LOW_CODE_2026-12-01.md`
- `docs/architecture/tool-execution.md`
