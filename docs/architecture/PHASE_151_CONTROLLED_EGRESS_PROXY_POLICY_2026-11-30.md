# Controlled Egress Proxy Policy

Date: 2026-11-30
Status: Policy template added; proxy deployment and runtime verification NOT completed

## Purpose

Provide a default-deny HTTPS egress policy for DANG Core's API and MCP HTTP clients. Application code requires both `DANG_EGRESS_POLICY_ENFORCED=true` and an explicit `DANG_EGRESS_PROXY_URL`, then passes that proxy URL into the configured HTTPX adapters. Ambient proxy variables remain disabled.

## Deployment templates

- `deploy/egress-proxy/squid.conf`: HTTPS CONNECT only, source-subnet restriction, destination IP deny lists for private/reserved IPv4 and IPv6 ranges, explicit domain allowlist, and final deny-all rule.
- `deploy/egress-proxy/allowed_domains.example.txt`: intentionally empty allowlist template. Operators add only exact FQDNs required by configured API and MCP targets.

The proxy must be reachable only from the DANG application network. Do not publish port 3128 publicly. Replace the sample source CIDR with the actual isolated application subnet.

## Deployment topology requirements

- Put DANG workers and the proxy on a private client network.
- Do not give DANG workers a direct outbound Internet route; only the proxy should have outbound connectivity.
- Do not expose the proxy listener publicly.
- Configure `DANG_EGRESS_PROXY_URL` to the proxy's private address.
- Keep `DANG_EGRESS_POLICY_ENFORCED=false` until the proxy is deployed and acceptance tests pass.
- Validate destination IP enforcement at connection time, including IPv4 and IPv6, to resist DNS rebinding.

## Required acceptance tests

1. `squid -k parse` succeeds against the exact deployed Squid version.
2. An approved FQDN on TCP/443 succeeds through the proxy.
3. Unknown FQDN, IP-literal URL, HTTP URL, and non-443 CONNECT are denied.
4. Loopback, RFC1918, CGNAT, link-local, multicast, reserved, metadata, IPv4-mapped IPv6, IPv6 ULA, and IPv6 link-local destinations are denied.
5. DNS answers changing from a public address to a private/metadata address are denied for both A and AAAA.
6. Redirects to unapproved domains are not followed by clients and are denied by the proxy if attempted independently.
7. Workers cannot connect directly to destinations outside explicitly permitted internal services.
8. Repeat tests from every worker/network namespace and after proxy restart or DNS cache expiry.

## Security caveats

This is a configuration template, not a running proxy. The allowlist is empty by design. The sample client subnet is illustrative. No proxy version is pinned, no container is deployed, and no firewall or routing rule is installed. Do not set `DANG_EGRESS_POLICY_ENFORCED=true` merely because these files exist.

The proxy does not inspect TLS payloads; it authorizes the CONNECT hostname, destination IP, and port only.
