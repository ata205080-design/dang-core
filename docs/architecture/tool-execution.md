# Tool Execution

DANG Core owns trusted identity context, tenant authorization, tool selection policy, approval enforcement, idempotency, dispatch, and result verification.

## Supported execution providers

- `local`: explicitly registered in-process functions
- `api`: server-configured tenant-scoped HTTP targets
- `mcp`: server-configured tenant-scoped MCP targets and explicit remote-tool bindings

The database registry stores the provider and `execution_target_ref`. The reference resolves only through trusted server-side configuration. Model output may contain business arguments, but never endpoint URLs, credentials, arbitrary headers, or network destinations.

## Safety boundary

- Resolve tools within the authenticated organization.
- Revalidate tool version, provider, target reference, and actor permissions before execution.
- Apply approval and idempotency controls before side effects.
- Enforce egress policy for remote API and MCP requests.
- Treat uncertain external outcomes as `unknown_outcome`; never blindly retry a side effect.
- Verify the business effect before marking an external operation as complete.

DANG dispatches directly through its local, API, and MCP adapters. It does not depend on an external workflow orchestrator.
