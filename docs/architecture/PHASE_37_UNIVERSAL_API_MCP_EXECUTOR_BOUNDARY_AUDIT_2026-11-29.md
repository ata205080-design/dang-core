# Phase 37 — Universal API/MCP Executor Boundary and Manifest Gap Audit
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope and safety
Read-only inspection of ToolDefinition/ToolExecutionRequest, ToolRegistry, SupabaseToolRegistry, ToolDispatcher, N8nAdapter, runtime_factory, and the existing Universal API/MCP architecture decisions.

No source code, SQL, Supabase data, n8n workflows, Cloudflare resources, secrets, CI configuration, or production settings were changed. No tests were executed.

## 1. Existing governed execution boundary is reusable
The existing path is:
SupabaseToolRegistry -> GuardrailEngine / ToolDispatcher -> ToolExecutor -> N8nAdapter.
ToolDispatcher already performs tenant-scoped lookup, role authorization, exact tool version matching, input JSON Schema validation, approval checks, durable idempotency reservation/completion, and output schema validation.

API and MCP must reuse this path. They must not execute directly from AgentCore, Planner, an MCP server discovery response, or n8n workflow metadata.

## 2. Runtime currently supports only the n8n execution protocol
The active runtime factory constructs exactly one executor: N8nAdapter. ToolDefinition requires a workflow_id, and SupabaseToolRegistry resolves a tool through workflow_registry.n8n_workflow_id. No protocol discriminator, API endpoint manifest, MCP server/transport identity, MCP tool name, or connection-instance reference is carried by the current ToolDefinition.

Therefore, although the architecture defines API and MCP as first-class protocols, the active source runtime is still n8n-specific. This is a real implementation gap; the architecture document must not be mistaken for shipped capability.

## 3. Per-tool timeout is stored but not enforced by the active dispatcher
ToolDefinition exposes timeout_seconds (1–300), and SupabaseToolRegistry reads config.timeout_seconds. However:
- ToolDispatcher invokes the executor with only the normalized payload.
- N8nAdapter uses its constructor-level timeout, default 30 seconds.
- The per-tool timeout value is not passed to or enforced by N8nAdapter.
Thus, an individual registered tool can advertise a timeout that does not control its actual execution deadline. A future generic executor contract must make timeout an enforced server-side execution parameter, not merely registry metadata.

## 4. Connection and secret lifecycle are not represented in the active tool contract
The active registry query does not load tool_registry.secret_ref or workflow_registry.credential_ref. The current execution contract does not identify a tenant connection instance, granted scopes, credential reference, provider identity, or credential version. This is consistent with the earlier live-schema audit: nullable reference fields exist, but their vault target and lifecycle are unverified.

Do not pass raw secrets through ToolDefinition, model context, Planner output, n8n payloads, MCP discovery metadata, logs, or the mobile app. A server-side vault integration and tenant-scoped connection authorization must be selected and verified before enabling authenticated external API/MCP operations.

## 5. Manifest requirements before runtime expansion
The next additive contract should be versioned and closed, with at least:
- connector_id and protocol (api|mcp)
- connector and operation version
- tenant connection reference and authenticated owner
- provider/server identity and transport/endpoint reference
- auth type and secret reference (reference only)
- requested and granted scopes
- operation/tool identifier and immutable input/output schemas
- risk, approval, actor roles and policy version
- timeout, rate/concurrency limits, retry and idempotency policy
- cost/metering category and audit correlation fields
- health/verification state

Discovery output is untrusted metadata. Admin-selected operations only may be registered as tools. Every call still passes current tenant, actor, role, schema, risk, approval, budget, idempotency, and audit checks.

## 6. Delivery gate
Do not add API or MCP runtime adapters yet. The preceding execution foundation is not green:
- active AgentCore does not create/claim/persist/close durable Agent Runs;
- recovery has no registered business-effect verifier and does not close parent runs;
- approval decisions do not continue the same immutable paused plan;
- run-step fencing token rotation can block a legitimate new lease owner;
- the canonical baseline SQL provenance is incomplete;
- no positive authenticated end-to-end Agent Core -> n8n business operation has been proven.

Adding API/MCP execution before these gates pass would multiply the number of external side-effect paths before the common execution lifecycle is safe.

## 7. Recommended order
1. Recover exact canonical baseline migration sources and reconcile schema.
2. Repair and test run-step fencing takeover in disposable PostgreSQL.
3. Implement durable Agent Run create/get, immutable plan snapshots, lease-fenced step lifecycle, terminal closure, and deterministic replay.
4. Connect approval decisions to exact stored run/step continuation.
5. Prove positive disposable-tenant FastAPI -> registry -> n8n -> authoritative business-effect verification.
6. Add closed connector manifest models and validation-only tests.
7. Add a generic outbound API executor and MCP adapter behind ToolDispatcher, each with enforced timeout and tenant connection scope.
8. Add connection lifecycle, approved vault references, webhook ingress and usage metering after their respective schema/provider gates.

## Outcome
The universal API/MCP architecture is valid as a target, but the runtime remains n8n-only. The audit found a concrete timeout enforcement mismatch and missing connection/protocol fields in the current tool contract. No implementation change was made because the common durable execution and positive E2E gates remain blocked; this preserves existing working subsystems and avoids opening new external side-effect paths prematurely.
