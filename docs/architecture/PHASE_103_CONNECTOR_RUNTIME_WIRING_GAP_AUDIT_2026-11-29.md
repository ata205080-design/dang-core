# Phase 103 — Connector Runtime Wiring Gap Audit

Date: 2026-11-29

## Scope

This phase continues the API/MCP implementation work by tracing the actual production assembly path from Agent Core through the registry and dispatcher to the external executor. It does not repeat the protocol readiness inventory and does not change application or infrastructure code.

## Exact production wiring found

### Runtime factory

`apps/api/src/dang/core/runtime_factory.py` currently:

1. Requires `DANG_N8N_WEBHOOK_URL` and `DANG_N8N_SHARED_SECRET` to build Agent Core.
2. Creates one `SupabaseToolRegistry`.
3. Creates one `SupabaseExecutionPersistence`.
4. Creates one `ToolDispatcher`.
5. Injects a single `N8nAdapter` as the dispatcher's executor.
6. Injects that dispatcher into `AgentCore`.
7. Injects the same registry into `GuardrailEngine`.

This is a clear single-executor production assembly. Even if an API or MCP manifest exists, it cannot be executed by the production Agent Core until the executor assembly and trusted tool resolution are extended.

### Dispatcher contract

`ToolDispatcher` intentionally depends on one `ToolExecutor` protocol with:
- `execute(payload)`
- optional `execute_with_timeout(payload, timeout_seconds=...)`

The dispatcher builds a normalized payload containing request/trace/organization/actor, tool ID/version/workflow ID, trusted registry-resolution metadata, arguments and idempotency/approval references. It centrally enforces authorization, approval, idempotency leases, uncertain-outcome quarantine, timeout forwarding and output-schema validation.

This is the correct single enforcement boundary and should remain unchanged in principle.

### Registry contract

`ToolDefinition` currently contains:
- tool ID and version;
- organization ID and enabled state;
- allowed roles and risk/approval policy;
- workflow ID;
- registry record ID;
- input/output schemas;
- timeout.

It has no typed executor protocol, connector-instance ID, approved operation ID, secret reference, or connector manifest version. The current Supabase registry resolves `tool_registry` and `workflow_registry` records to an n8n workflow. It does not resolve API/MCP connection instances.

## Consequence

Adding API/MCP adapter classes alone would not enable API/MCP in production. The system needs a trusted, tenant-scoped execution target resolved before dispatch. The model must select only a registered tool ID and arguments; it must never choose the protocol, endpoint, host, credentials, connector instance, or authorization scope.

## Minimal safe extension seam

Do not change the dispatcher to contain provider-specific logic. Introduce a provider-neutral execution target resolved by the trusted registry and consumed by a composite executor behind the existing `ToolExecutor` protocol.

Required immutable execution target fields (names are conceptual until aligned with recovered schema):
- protocol: `n8n | api | mcp`;
- tenant-owned connection ID;
- connector/manifest version;
- approved operation/tool ID;
- endpoint identity or server identity resolved from server-side configuration;
- server-side secret reference;
- allowed method and bounded path/operation;
- request/response schema versions;
- timeout and quota policy;
- approval/risk policy.

The dispatcher must pass only a server-authenticated execution envelope. The composite executor must re-resolve or validate the target against the same trusted registry version before network execution. A plan must be rejected if the target/manifest version changed after planning or approval.

## Required changes after canonical schema recovery

1. Map existing live and historical connector-related tables and config fields. Do not assume the conceptual fields above already exist.
2. Extend the trusted registry adapter to return a typed execution target without broadening tenant or user permissions.
3. Add a composite executor that routes only by the trusted execution target, not model payload.
4. Keep the existing n8n adapter behavior and tests intact.
5. Add API adapter and MCP adapter independently, each with fake transport tests.
6. Ensure connector version, operation identity, and target identity participate in plan/approval fingerprints and idempotency identity.
7. Revalidate connector disablement/revocation immediately before execution, including approval continuation.
8. Add per-connection quotas and usage accounting by reusing the existing billing ledger/metering service.
9. Keep API/MCP feature flags off until the complete integration test suite passes.

## Critical safety gates

- No database migration until the seven missing canonical baseline sources have been recovered and reconciled.
- No secrets in `tool_registry.config`, model prompts, execution payloads, result objects, logs, or ordinary database rows.
- No API or MCP execution based solely on a client-supplied URL.
- No automatic retry of an external side effect after an ambiguous outcome.
- MCP discovery remains untrusted until an administrator explicitly approves each tool and its schema.
- Preserve the existing approval, idempotency, lease fencing, audit, output validation and billing paths.
- Do not require n8n credentials for API/MCP-only deployment once a safe runtime composition is implemented; however, do not remove the existing n8n requirement or alter deployment behavior before compatibility tests prove the replacement.

## Verification status

- Source files were fetched from the safe integration branch and reviewed.
- This is a source-level wiring audit only.
- No application code, dependency, DB schema/data, Storage policy, n8n workflow, Cloudflare configuration, Neon resource, payment setting, secret, production deployment, PR merge, or default branch was changed.
- No runtime tests were run or claimed.

## Next implementation gate

Recover the canonical baseline and map existing connector/secret/billing contracts. Then implement the typed execution-target contract and composite executor as a backward-compatible extension behind the current `ToolExecutor` interface, with the n8n adapter retained as the first route.
