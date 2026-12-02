# Outbound Integration Egress Security Review

Date: 2026-11-30
Status: Partial hardening committed; production egress gate remains open

## Implemented controls

- API and MCP adapters resolve targets by `(organization_id, execution_target_ref)`.
- Requests use exact configured hostnames, HTTPS, bounded timeouts and body sizes, disabled redirects, and `trust_env=False`.
- IP literals and non-global DNS answers are rejected during preflight.
- Target references and credentials come from trusted server-side catalogs, not model-provided URLs or credentials.
- Regression coverage exists for private-address rejection and malformed/unbounded identifiers.

## DNS rebinding limitation

DNS preflight is defense in depth, not a complete DNS-rebinding defense. The HTTPX request path performs its own connection resolution after preflight. A hostile or compromised DNS authority could return a public address during validation and a private address at connection time.

The current adapters are therefore not approved for unrestricted production egress solely on the basis of preflight. Before enabling customer-managed destinations, the runtime/network must enforce outbound policy at connection time and block loopback, private, link-local, reserved, metadata-service, and other prohibited ranges. A transport that pins validated DNS results to the actual connection is preferred.

## Remaining production gates

1. Implement and verify connection-time DNS pinning or an enforced egress proxy/firewall.
2. Apply the same policy to API, MCP, and all future HTTPX integration clients.
3. Recover the seven exact historical baseline migrations before any canonical database change.
4. Implement tenant self-service connection metadata and encrypted credential lifecycle only after selecting a managed KMS/Vault design.
5. Add disposable PostgreSQL integration tests for the operation ledger, outbox, leases, and worker.
6. Run the full Python quality workflow and retain successful evidence.

## Operational status

No canonical Supabase schema or data was changed. No live customer credential was added or rotated. No integration was activated. No deployment or PR merge was performed. Egress policy and self-service credential lifecycle remain incomplete and must not be represented as production-ready.
