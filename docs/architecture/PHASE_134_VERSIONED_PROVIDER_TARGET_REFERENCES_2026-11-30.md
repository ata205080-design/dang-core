# Phase 134 — Versioned Provider Target References

Status: Superseded by the Python-native execution decision dated 2026-12-01.

The active durable execution contract binds the selected provider and server-resolved target reference into the execution snapshot and idempotency fingerprint. Supported providers are `local`, `api`, and `mcp`. Remote target drift is rejected before dispatch.

Local tools are explicitly registered Python callables and do not resolve tenant-controlled import paths. API and MCP targets are resolved from trusted server-side configuration.

Current contracts:
- `docs/architecture/ADR_PYTHON_NATIVE_EXECUTION_NO_LOW_CODE_2026-12-01.md`
- `docs/architecture/tool-execution.md`
