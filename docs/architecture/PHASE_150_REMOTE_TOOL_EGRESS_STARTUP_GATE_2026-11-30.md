# Remote Tool Egress Startup Gate

Date: 2026-11-30
Status: Startup gate implemented; connection-time enforcement remains external and unverified

## Scope

This phase governs outbound HTTP connections made by configured API and MCP tool adapters. It does not claim to govern model-provider traffic, arbitrary custom injected executors, or unrelated application networking.

## Implemented

- A fail-closed startup check requires both `DANG_EGRESS_POLICY_ENFORCED=true` and a valid `DANG_EGRESS_PROXY_URL` before environment-configured API or MCP adapters can be enabled.
- API and MCP HTTPX clients use the explicit proxy while retaining `trust_env=False`; ambient proxy variables are not used.
- The attestation defaults to false and the proxy URL defaults to empty in `.env.example`.
- Focused tests cover default-deny behavior, strict boolean parsing, and runtime wiring.

## Security limitation

The setting is an operator attestation only. The code routes requests through `DANG_EGRESS_PROXY_URL`, but it does not install the proxy or prove that the proxy enforces firewall ACLs, DNS pinning, or connection-time IP filtering.

Do not set the attestation to true until the deployed proxy enforces outbound destinations at connection time. The network policy must deny loopback, private, link-local, multicast, reserved, and cloud metadata ranges; permit only approved destinations and ports; apply to IPv4 and IPv6; prevent redirect escapes; and cover every worker process and network namespace.

## Not implemented / not claimed

- No connection-time DNS pinning or custom HTTPX resolver/transport has been introduced.
- No proxy instance, firewall ACL, deployment policy, or runtime network namespace has been configured or verified.
- Custom injected executors remain the caller's responsibility.
- No production integration was activated, no migration was applied, and no deployment or PR merge was performed.

## Validation status

Source-level regression tests exist. The full Python and disposable PostgreSQL workflow remains a release gate; do not claim a pass until CI confirms it.
