# Phase 150 — Remote Tool Egress Startup Gate

Date: 2026-11-30  
Status: Startup gate implemented; connection-time enforcement remains external and unverified

## Scope

This phase addresses outbound HTTP connections made by remote tool providers:
API, MCP, the optional n8n webhook adapter, and the n8n recovery observer. It does
not claim to govern model-provider traffic, arbitrary custom injected executors,
or unrelated application networking.

## Implemented

- Added a fail-closed startup check requiring
  `DANG_EGRESS_POLICY_ENFORCED=true` before the environment-configured API,
  MCP, or n8n tool adapters can be enabled.
- Applied the same gate before constructing the environment-configured n8n
  recovery observer.
- The setting defaults to false and is documented in `.env.example`.
- Added focused tests for default-deny behavior, strict boolean parsing, and
  runtime/recovery wiring.

## Security limitation

The setting is an operator attestation only. It does not install a firewall,
proxy, DNS pinning transport, or connection-time IP filter. Setting it to true
without independently deployed and verified network controls defeats the
operational protection intended by this gate. Do not set it to true until the
deployment platform enforces outbound destinations at connection time.

The required network policy must deny loopback, private, link-local, multicast,
reserved, and cloud metadata ranges; permit only approved destinations and
ports; apply to IPv4 and IPv6; prevent redirects from escaping policy; and cover
all worker processes and container/network namespaces. Prefer a controlled
egress proxy or firewall with auditable policy and DNS-rebinding resistance.

## Not implemented / not claimed

- No connection-time DNS pinning or custom HTTPX transport was introduced.
- No firewall, egress proxy, deployment policy, or runtime network namespace was
  configured or verified.
- Custom injected executors remain the caller's responsibility.
- No production integration was activated, no migration was applied, and no
  deployment or PR merge was performed.

## Validation status

Source-level regression tests were added. They have not yet been executed on a
confirmed CI runner; no test pass is claimed. The full Python and disposable
PostgreSQL workflow remains a release gate.
