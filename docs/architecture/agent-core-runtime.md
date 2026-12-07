# Agent Core Runtime

Agent Core is opt-in. Set `DANG_AGENT_CORE_ENABLED=true` only after the canonical Supabase execution migrations, model provider, and knowledge services are configured and verified.

## Tool execution

DANG supports these execution providers:
- `local`: explicitly registered in-process functions
- `api`: tenant-scoped server-side API targets
- `mcp`: tenant-scoped MCP targets with explicit tool bindings

Every tool definition must carry a server-owned `execution_target_ref`. Endpoint URLs, credentials, headers, and target references are never accepted from model-generated arguments.

## Recovery

Recovery remains opt-in and is invoked through the authenticated internal batch endpoint. Configure:
- `DANG_RECOVERY_ENABLED=false`
- `DANG_RECOVERY_WEBHOOK_KEY`
- `DANG_RECOVERY_WORKER_ID`
- `DANG_RECOVERY_BATCH_LIMIT`
- `DANG_RECOVERY_MAX_CONCURRENCY`

When recovery is enabled, the application must receive an injected provider-neutral `ExecutionObserver`. The runtime does not construct an observer from environment-specific workflow credentials and does not activate a scheduler automatically.

## Egress

Remote API and MCP adapters require the explicit egress policy acknowledgement and use the configured controlled egress proxy. Keep the runtime disabled until network policy enforcement has been deployed and verified.
