# Phase 150 — Remote Tool Egress Startup Gate

Date: 2026-11-30  
Status: Startup gate implemented; connection-time enforcement remains external and unverified

## Scope

This phase addresses outbound HTTP connections made by remote tool providers:
API, MCP, the optional external integration provider webhook adapter, and the external integration provider recovery observer. It does
not claim to govern model-provider traffic, arbitrary custom injected executors,
or unrelated application networking.

## Implemented

- Added a fail-closed startup check requiring both
  `DANG_EGRESS_POLICY_ENFORCED=true` and a valid `DANG_EGRESS_PROXY_URL` before
  environment-configured API, MCP, or external integration provider tool adapters can be enabled.
- Wired API, MCP, external integration provider webhook, and external integration provider recovery HTTPX clients to use the explicit
  proxy while retaining `trust_env=False`; ambient proxy variables are not used.
- Applied the same gate before constructing the environment-configured external integration provider
  recovery observer.
- The attestation defaults to false and the proxy URL defaults to empty in `.env.example`.
- Added focused tests for default-deny behavior, strict boolean parsing, and
  runtime/recovery wiring.

## Security limitation

The setting is an operator attestation only. The code routes requests through
`DANG_EGRESS_PROXY_URL`, but it does not install the proxy or prove that the
proxy enforces a firewall ACL, DNS pinning, or connection-time IP filtering.
Setting the attestation to true without independently deployed and verified
proxy policy defeats the intended protection. Do not set it to true until the
proxy enforces outbound destinations at connection time.

The required proxy/network policy must deny loopback, private, link-local,
multicast, reserved, and cloud metadata ranges; permit only approved destinations
and ports; apply to IPv4 and IPv6; prevent redirects from escaping policy; and
cover all worker processes and container/network namespaces. It must resolve and
validate destinations at connection time to resist DNS rebinding.

## Not implemented / not claimed

- No connection-time DNS pinning or custom HTTPX resolver/transport was introduced.
- No egress proxy instance, firewall ACL, deployment policy, or runtime network
  namespace was configured or verified; the proxy URL must be supplied by deployment.
- Custom injected executors remain the caller's responsibility.
- No production integration was activated, no migration was applied, and no
  deployment or PR merge was performed.

## Validation status

Source-level regression tests were added. They have not yet been executed on a
confirmed CI runner; no test pass is claimed. The full Python and disposable
PostgreSQL workflow remains a release gate.
