# Phase 151 — Controlled Egress Proxy Policy

Date: 2026-11-30  
Status: Policy template added; proxy deployment and runtime verification NOT completed

## Purpose

Provide a default-deny HTTPS egress policy for DANG Core's API, MCP, external integration provider
webhook, and external integration provider recovery observer HTTP clients. The application code already
requires both `DANG_EGRESS_POLICY_ENFORCED=true` and an explicit
`DANG_EGRESS_PROXY_URL`, then passes that proxy URL into the four HTTPX
adapters. Ambient proxy variables remain disabled.

## Added deployment templates

- `deploy/egress-proxy/squid.conf`: HTTPS CONNECT only, source-subnet restriction,
  destination IP deny list for private/reserved IPv4 and IPv6 ranges, explicit
  domain allowlist, and final deny-all rule.
- `deploy/egress-proxy/allowed_domains.example.txt`: intentionally empty
  allowlist template. Operators must add only the exact FQDNs required by their
  configured API, MCP, and external integration provider integrations.

The proxy must be reachable only from the DANG application network. Do not
publish port 3128 publicly. The source CIDR in the Squid template
(`172.30.0.0/16`) must be replaced with the actual isolated application subnet.

At deployment, mount `squid.conf` as `/etc/squid/squid.conf` and copy the
operator-populated `allowed_domains.example.txt` to
`/etc/squid/allowed_domains.txt`. Keep that allowlist under change control; do
not add wildcard or parent-domain entries unless each subdomain is explicitly
approved.

## Deployment topology requirements

- Put DANG workers and the proxy on a private client network.
- Do not give DANG workers a direct outbound Internet route; only the proxy
  should have outbound connectivity.
- Do not expose the proxy listener to the public Internet.
- Configure `DANG_EGRESS_PROXY_URL` to the proxy's private address.
- Keep `DANG_EGRESS_POLICY_ENFORCED=false` until the proxy is deployed and all
  acceptance tests below pass.
- The proxy must validate the resolved destination IP at connection time,
  including IPv4 and IPv6, and must not permit DNS-rebinding to bypass the
  destination ACL. This template uses Squid's destination-IP ACL; validate the
  exact Squid version's resolution/connection behavior with the rebinding tests
  before attesting enforcement.

## Required acceptance tests before enabling integrations

1. `squid -k parse` succeeds against the exact deployed Squid version.
2. Approved FQDN on TCP/443 succeeds through the proxy.
3. Unknown FQDN, IP-literal URL, HTTP URL, and non-443 CONNECT are denied.
4. Loopback, RFC1918, CGNAT, link-local, multicast, reserved, metadata, IPv4
   mapped IPv6, IPv6 ULA, and IPv6 link-local destinations are denied.
5. DNS answers that change from a public address to a private/metadata address
   between validation and connection are denied; include both A and AAAA.
6. Redirects to unapproved domains are not followed by clients and are denied
   by the proxy if attempted independently.
7. A DANG worker cannot connect directly to any public or private destination
   except the explicitly permitted internal services; the proxy is the only
   outbound path.
8. Repeat tests from every worker/container/network namespace and after proxy
   restart or DNS cache expiry.

## Security caveats

- This is a configuration template, not a running proxy.
- The allowlist is empty by design; integrations will fail closed until an
  operator adds the necessary exact domains.
- The sample client subnet is illustrative and must be replaced.
- No proxy image/version is pinned, no container is deployed, no firewall or
  routing rule is installed, and no acceptance test has been executed.
- Do not set `DANG_EGRESS_POLICY_ENFORCED=true` merely because these files exist.
- The proxy does not inspect TLS payloads; it authorizes the CONNECT hostname,
  destination IP, and port only.

## References

- Squid `http_access` directive and default-deny guidance:
  https://www.squid-cache.org/Doc/config/http_access/
- Squid `acl` directive, including `dst` destination-IP ACL:
  https://www.squid-cache.org/Doc/config/acl/
- Squid ACL ordering and deny-all guidance:
  https://wiki.squid-cache.org/SquidFaq/SquidAcl
