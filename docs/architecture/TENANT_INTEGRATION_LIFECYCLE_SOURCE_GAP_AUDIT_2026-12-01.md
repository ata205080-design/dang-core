# Tenant Integration Lifecycle — Source Gap Audit

Date: 2026-12-01
Scope: Read-only source review of the current `feature/backend-architecture-alignment` head (`2b4c295ef5b8287426d92e2bf6d6bbcb30fe92b3`).
Status: Partial foundations exist; self-service tenant integration lifecycle is not implemented or production-ready.

## Evidence reviewed

- `docs/architecture/PHASE_148_TENANT_SCOPED_INTEGRATION_CREDENTIALS_DESIGN_2026-11-30.md`
- `docs/architecture/PHASE_149_OUTBOUND_INTEGRATION_EGRESS_SECURITY_REVIEW_2026-11-30.md`
- `apps/api/src/dang/core/config.py`
- `apps/api/src/dang/core/runtime_factory.py`
- `apps/api/src/dang/integrations/supabase_rest.py`
- `apps/api/src/dang/integrations/supabase_identity.py`
- `apps/api/src/dang/tools/supabase_registry.py`
- `apps/api/src/dang/tools/adapters/api.py`
- `apps/api/src/dang/tools/adapters/mcp.py`
- `apps/api/src/dang/tools/egress_policy.py`
- `apps/api/src/dang/core/security.py` and `tenant.py`

This is a bounded source audit of the listed files and existing architecture records, not a claim that every repository path or every database object was exhaustively searched.

## What is present

1. **Server-side bootstrap target catalogs:** API and MCP destinations are loaded from `DANG_API_TARGETS_JSON` and `DANG_MCP_TARGETS_JSON`. Target records bind an organization UUID, target reference, fixed hostname/URL, and a named environment secret.
2. **Secret handling at process configuration:** Pydantic `SecretStr` is used for configured secrets; dynamic API/MCP secrets are restricted to a fixed environment-variable naming pattern and excluded from settings repr.
3. **Tenant-keyed dispatch:** API/MCP executors resolve destinations by `(organization_id, execution_target_ref)`; target objects validate that their organization matches the map key. Tool registry reads are filtered by organization ID.
4. **Authentication/membership foundation:** Supabase identity code verifies the user access token and resolves active organization membership server-side. The REST client requires organization filters for tenant-scoped reads.
5. **Outbound request hardening:** API/MCP clients use HTTPS target validation, bounded request/response sizes and timeouts, disabled redirects, `trust_env=False`, and an optional controlled proxy. DNS preflight is present.

These controls are useful foundations, but an environment-managed bootstrap catalog is not tenant self-service connection management.

## Gaps established by the reviewed source and architecture records

### A. Connection lifecycle / tenant self-service — missing
- No reviewed integration connection service/API provides tenant-admin create, read, update, disable, revoke, or delete lifecycle.
- No persistent connection record contract was found in the reviewed implementation paths for provider, target, lifecycle state, creator/updater, key version, or rotation status.
- Current target definitions are deployment/operator-managed environment configuration, not business-admin-managed connections.
- The Phase 148 architecture record itself marks CRUD, audit, credential lifecycle, and migration as future work.

### B. Credential encryption and rotation — missing
- API/MCP target secrets are loaded from deployment environment variables into in-process target objects.
- No envelope-encryption/KMS/Vault adapter, ciphertext persistence, key-version migration, per-connection decryption authorization, rotation workflow, or revocation workflow was identified in the reviewed source.
- `SecretStr` limits accidental display; it is not encryption-at-rest or a credential lifecycle system.
- Do not store plaintext credentials in tenant rows, operation payloads, prompts, tool results, logs, or audit details.

### C. OAuth lifecycle — not established
- No OAuth authorization-start/callback implementation, state/PKCE binding, tenant/user-bound callback validation, token exchange, refresh-token rotation, or provider token revocation flow was identified in the reviewed source.
- OAuth must not be inferred from ordinary Supabase user-token verification.

### D. Inbound tenant webhooks — not established for integrations
- The reviewed code contains existing internal worker/recovery webhook configuration, but this does not establish provider-specific tenant integration webhook registration or signature verification.
- No reviewed implementation demonstrates per-connection webhook secrets, HMAC/signature validation, timestamp/replay-window checks, provider event ID deduplication, or atomic durable event acceptance.
- Tenant identity must be resolved from a registered endpoint/connection, not trusted from the event body.

### E. Authorization, RLS, and audit — partial foundation, lifecycle proof absent
- Server-side membership resolution and organization-keyed tool/target lookups exist.
- This review did not establish an integration-connections table with verified RLS policies/grants, mutation RPC boundaries, role-specific CRUD enforcement, or immutable audit records for connection and credential lifecycle events.
- Cross-tenant negative tests are still required for connection lookup, OAuth callback binding, webhook-secret selection, and provider dispatch.

### F. Egress — hardened but not fully attested
- API/MCP adapters perform DNS preflight, but the code and Phase 149 review explicitly acknowledge the DNS-rebinding gap between preflight and the HTTP client's connection.
- A configured proxy and an operator acknowledgement do not by themselves prove destination/IP enforcement at connection time.
- Production use requires verified connection-time DNS pinning or an enforced proxy/firewall, with live allowed/denied destination tests covering every remote adapter.

## Required implementation sequence

1. Recover the seven authoritative historical baseline migration sources. Do not reconstruct them from schema snapshots and do not run canonical migrations before provenance and full-chain validation.
2. Select and threat-model a managed KMS/Vault design; define key ownership, envelope format, rotation, revocation, backup, and recovery.
3. Design tenant-scoped connection schema, RLS, grants, server-only RPC boundaries, uniqueness, lifecycle states, and immutable audit events.
4. Implement Python/FastAPI connection CRUD with server-derived actor and tenant context and role authorization.
5. Implement encrypted credential persistence and narrowly scoped decryption at call time; add redaction and no-secret-persistence tests.
6. Implement OAuth state/PKCE and tenant/user-bound callback, refresh, rotation, and revoke flows where providers require OAuth.
7. Implement provider-specific signed webhook ingress, replay protection, durable idempotent acceptance, and tenant-aware Python worker processing.
8. Enforce egress at connection time for all API/MCP/integration clients; verify live allowed and blocked destination probes.
9. Add disposable PostgreSQL 17 and application integration tests for RLS isolation, credential lifecycle, OAuth cross-tenant attempts, webhook replay/signature failures, revocation, retries, and audit immutability.
10. Only after exact baseline recovery and successful ordered migration validation, request explicit approval for any canonical migration or live integration activation.

## Release decision

**Not ready for customer-managed integrations or production activation.** The current implementation is a controlled operator-configured API/MCP target mechanism with tenant-keyed dispatch and useful outbound hardening. It is not yet a complete SaaS integration connection, credential, OAuth, or webhook lifecycle.

No code runtime, database schema, production data, credentials, deployment, or live integration was changed during this audit. No tests were run as part of this source-only review.
