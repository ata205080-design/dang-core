# n8n Execution Observer

The read-only `N8nExecutionObserver` retrieves an execution by its n8n execution ID and expected workflow ID using the n8n public API.

## Safety behavior

- Uses HTTPS only and the `X-N8N-API-KEY` header.
- Requests execution data with `includeData=true`.
- Rejects both execution ID and workflow ID mismatches before interpreting status or output.
- Treats missing, non-string, or otherwise unsupported status values as `unknown` so malformed API responses cannot be mistaken for successful executions.
- Maps unknown or unsupported statuses to `unknown`, which the recovery planner defers for manual review.
- Treats non-empty node run data as execution evidence only. It does not prove that an external business effect (for example, an inventory adjustment or payment) actually committed.
- Never starts, retries, cancels, or modifies an n8n execution.

## Configuration

Inject the n8n API base URL and API key from server-side secret configuration. Never store the API key in workflow input, tenant data, Git, or logs.

The observer is a read-only component. It does not make the Recovery Worker a deployed service; scheduler discovery and concrete evidence verification remain separate integration tasks.

- Execution identity is type-strict: the returned `id` must be a string exactly equal to the requested execution ID; coercible non-string values are rejected.
- Regression coverage includes a numeric execution ID that would otherwise stringify to the requested ID. Tests are source-added and not yet CI-verified.
