# Phase 149 — Outbound Integration Egress Security Review

Date: 2026-11-30  
Status: Partial hardening committed; production egress gate remains open

## Implemented in this phase

- The external integration provider execution observer now performs a DNS preflight before each request and rejects empty DNS answers or any answer that is not a globally routable IP address.
- Observer workflow and execution identifiers must be bounded printable strings before they are used in request construction.
- Regression coverage was added for private-address rejection and malformed/unbounded identifiers.
- Existing API and MCP adapters already resolve targets by `(organization_id, execution_target_ref)`, enforce exact configured hostnames, reject IP literals and non-global DNS answers, use HTTPS, disable redirects and ambient proxy environment configuration, and bound request/response sizes and timeouts.
- Existing API/MCP target references are selected from trusted server-side catalogs, not from model-provided URLs or credentials.

## Important limitation — DNS rebinding

DNS preflight is defense in depth, not a complete DNS-rebinding defense. The current HTTPX request path performs its own connection resolution after the preflight check. A hostile or compromised DNS authority could return a public address during validation and a private address at connection time.

Therefore, the current adapters are not approved for unrestricted production egress solely on the basis of this preflight. Before enabling arbitrary customer-managed destinations, the runtime/network must enforce outbound egress policy that blocks loopback, private, link-local, reserved, metadata-service, and other prohibited ranges at connection time. A transport that pins the validated DNS result to the actual connection is an additional preferred control.

## Remaining production gates

1. Implement and verify connection-time DNS pinning or an equivalent enforced egress proxy/firewall. A code comment or DNS preflight is not evidence of enforcement.
2. Apply the same egress policy to API, MCP, external integration provider webhook, external integration provider observer, and any future HTTPX integration.
3. Recover the seven exact historical baseline migrations before any canonical database change.
4. Implement tenant self-service connection metadata and encrypted credential lifecycle only after selecting a managed KMS/Vault key-management design.
5. Add disposable PostgreSQL integration tests for the operation ledger, outbox, leases, and worker; unit tests alone do not prove transactional behavior.
6. Run the full Python quality workflow and retain successful run evidence.

## Operational status

- No canonical Supabase schema or data was changed.
- No live customer credential was added or rotated.
- No outbound integration was activated.
- No deployment or PR merge was performed.
- The egress policy and self-service credential lifecycle remain incomplete and must not be represented as production-ready.
