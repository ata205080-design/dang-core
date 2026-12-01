# Tenant-Scoped Integration Connections and Credentials

Date: 2026-11-30
Status: Design only — implementation and migration not started

## Decision

FastAPI is the control plane and execution boundary for first-party integrations. Provider adapters use server-side asynchronous HTTPX clients. Business automation, webhooks, retries, and workflow orchestration are implemented directly in Python.

The current `DANG_API_TARGETS_JSON` and `DANG_MCP_TARGETS_JSON` environment catalogs are operator-managed bootstrap mechanisms. They are not the final self-service credential-management design for a multi-tenant SaaS product.

## Target architecture

```text
Tenant Admin
    |
    | authenticated connection setup / OAuth callback
    v
FastAPI Integration API
    |
    +--> Identity + active organization membership
    |
    +--> Integration Connection Service
    |       +--> tenant-scoped connection metadata
    |       +--> encrypted credential reference
    |       +--> audit events / rotation state
    |
    +--> Provider Router
            +--> HTTPX API adapter
            +--> HTTPX MCP adapter
            +--> explicitly registered local Python adapter
```

## Data model requirements

A future migration should introduce a tenant-scoped connection record with, at minimum:

- immutable connection ID and organization ID
- provider type and stable target reference
- endpoint/hostname policy and allowed operations
- credential ciphertext or external KMS/Vault reference
- encryption key version and credential rotation metadata
- connection state (pending, active, revoked, failed)
- creator/updater identity and timestamps

A unique constraint must prevent duplicate target references within one organization. All reads and mutations must be organization-scoped and role-checked server-side. Browser clients must never receive credential ciphertext, plaintext credentials, service-role keys, or master encryption keys.

## Credential protection

- Use envelope encryption backed by a managed KMS/Vault key where available.
- Decrypt credentials only inside the trusted FastAPI process immediately before a provider call.
- Keep only the master-key/KMS bootstrap reference in deployment secrets.
- Bind every credential lookup to both organization ID and connection ID.
- Never include credentials in operation payloads, prompts, logs, audit details, exception text, or persisted tool results.
- Support rotation, revocation, key-version migration, and least-privilege decryption.
- OAuth integrations must bind state/PKCE and callback completion to the initiating organization and user.

## Outbound HTTP security

Resolve a trusted connection by `(organization_id, target_ref)`; reject unknown or cross-tenant references before network I/O. Use HTTPS, exact hostname allowlists, bounded timeouts, request/response byte limits, no automatic redirects, and `trust_env=False`. Reject IP-literal destinations and non-public DNS answers for public SaaS integrations.

DNS preflight alone does not prevent DNS rebinding. Production must enforce outbound egress policy at connection time. A proxy/firewall and a transport that pins validated destinations are required controls before customer-managed destinations can be enabled.

Treat timeouts or malformed responses after side-effecting requests as ambiguous outcomes. Preserve provider idempotency references and quarantine rather than blindly retrying.

## Inbound webhooks

- Expose provider-specific FastAPI routes or a generic signed-event ingress.
- Resolve the tenant from a registered endpoint/connection identifier; never trust a tenant ID supplied only in the event body.
- Verify signatures, timestamp/replay windows, event IDs, payload size, and content type.
- Persist the accepted event and durable work item transactionally; acknowledge only after durable acceptance.
- Process asynchronously through tenant-aware Python workers.
- Enforce per-tenant rate limits and event idempotency.

## Background execution

PostgreSQL/Supabase remains the durable source of truth for queued work, retries, leases, and operation state. Celery executes background tasks and Redis acts as the broker, not as business-state storage. Workers must be tenant-aware, idempotent, observable, and recoverable.

## Implementation gates

1. Recover the seven exact historical baseline migrations before any canonical database migration.
2. Select the managed KMS/Vault mechanism and threat model.
3. Design and review RLS, grants, tenant uniqueness, and server-side RPC boundaries.
4. Add integration-connection CRUD APIs with manager/owner authorization and immutable audit events.
5. Add credential encryption/decryption, rotation, revocation, and no-secret-logging tests.
6. Add cross-tenant isolation tests for connection lookup, webhook signature selection, OAuth callback state, and provider dispatch.
7. Add HTTPX tests for redirect rejection, DNS/egress restrictions, response limits, timeouts, and ambiguous side effects.
8. Replay exact migrations on disposable PostgreSQL/Supabase, then staging.
9. Obtain explicit approval before production migrations or integration activation.

## Current implementation gap

The repository has tenant-keyed API/MCP target catalogs, fixed-host validation, server-side secrets, bounded HTTPX requests, and provider routing. These foundations do not yet provide self-service connection management, managed credential storage, OAuth lifecycle, tenant-managed webhook secrets, or verified production egress enforcement. Do not claim those capabilities complete.
