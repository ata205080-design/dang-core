# Phase 178 — Remote Tool, MCP, and Egress Security Audit

Date: 2026-12-08
Branch: `feat/dang-durable-runtime-wiring`
Pull request: #33 (Draft; not merged)

## Execution authorization chain

- Planner output is constrained to the role-filtered tool catalog and is treated as untrusted.
- Guardrail evaluation reloads the current organization tool definition and validates enabled state, tenant scope, role/permission, version, execution target, dependencies, and JSON Schema.
- Dispatcher reloads the tool and repeats authorization/schema/approval checks at execution time.
- High/critical-risk or explicitly approval-required tools require a persisted approval bound to organization, requester, tool/version, and payload fingerprint.
- The provider router fails closed if the selected provider adapter is missing; it does not silently execute through another provider.
- Idempotency and execution persistence are maintained separately from remote transport.

## API and MCP target controls

The reviewed API and MCP adapters both:
- require fixed HTTPS URLs on the exact configured DNS hostname (no IP-literal destinations);
- reject credentials embedded in URLs, query strings, fragments, redirects, and nonstandard ports;
- validate tenant-scoped target references and explicit tool bindings;
- validate the execution payload shape and actor/organization identifiers;
- cap request/response sizes and execution timeouts;
- disable redirect following;
- resolve DNS and reject non-global addresses before connecting;
- use only explicitly configured authentication header names and bounded secrets.

The MCP adapter additionally validates remote tool schemas, rejects external JSON Schema references, bounds schema size/depth/structure, and supports only explicitly bound remote tool names.

## Egress proxy enforcement

When remote API or MCP targets are configured through the default production runtime, the runtime requires:
- `DANG_EGRESS_POLICY_ENFORCED=true`
- a valid `DANG_EGRESS_PROXY_URL`

The proxy URL is then passed to both API and MCP HTTP clients. The application-side DNS check is defense in depth; the proxy/network layer is required to close the DNS-rebinding time-of-check/time-of-use gap. The repository includes Squid egress runtime tests; a passing Squid CI job verifies the proxy test fixture/runtime, not the user's production firewall or actual external MCP endpoints.

A custom injected registry/executor is an explicit alternate composition path and is not automatically wrapped in the default remote-target construction. Production callers using custom injection must provide equivalent egress controls themselves.

## Findings

No confirmed direct authorization bypass or unscoped remote-target selection was identified in the reviewed default execution path. The most important deployment condition remains that remote integrations must not be enabled without the configured egress proxy and corresponding network-level restrictions.

No real external MCP/API target was invoked in this audit. No endpoint credentials were read or changed.

## Evidence reviewed

- `apps/api/src/dang/core/agent.py`
- `apps/api/src/dang/guardrails/engine.py`
- `apps/api/src/dang/tools/dispatcher.py`
- `apps/api/src/dang/tools/policy.py`
- `apps/api/src/dang/tools/adapters/api.py`
- `apps/api/src/dang/tools/adapters/mcp.py`
- `apps/api/src/dang/tools/adapters/routing.py`
- `apps/api/src/dang/tools/egress_policy.py`
- `apps/api/src/dang/tools/supabase_registry.py`
- `apps/api/src/dang/core/runtime_factory.py`
- Related API/MCP/dispatcher/egress regression tests and the Squid runtime workflow.

## Safety

No live remote tool call, production database mutation, secret change, worker activation, deployment, or merge was performed.
