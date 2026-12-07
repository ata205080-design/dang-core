# Phase 148 — Tenant-Scoped Integration Connections and Credentials

Date: 2026-11-30  
Status: Design only — implementation and migration not started

## Decision

FastAPI is the control plane and execution boundary for every first-party integration. Provider adapters use server-side HTTP clients such as HTTPX. external integration provider remains an optional compatibility adapter and must never be required for normal integration traffic, webhook intake, scheduling, or business logic.

The current `DANG_API_TARGETS_JSON` / `DANG_MCP_TARGETS_JSON` environment configuration is an operator-managed bootstrap mechanism. It is not the final self-service credential-management design for a multi-tenant SaaS product.

## Target architecture

```text
Tenant Admin UI
    |
    | authenticated connection setup / OAuth callback
    v
FastAPI Integration API
    |
    +--> Identity + active organization membership
    |
    +--> Integration Connection Service
    |       |
    |       +--> tenant-scoped connection metadata
    |       +--> encrypted credential reference
    |       +--> audit events / rotation state
    |
    +--> Provider Router
            |
            +--> HTTPX API adapter
            +--> HTTPX MCP adapter
            +--> explicitly registered local adapter
            +--> optional external integration provider compatibility adapter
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

- Use envelope encryption backed by a managed KMS/Vault key where available. The application should decrypt only inside the trusted FastAPI process immediately before a provider call.
- Keep only the master-key/KMS bootstrap reference in deployment secrets; do not create one permanent environment variable per customer credential.
- Bind every credential lookup to both organization ID and connection ID. A model-generated tool argument may select an approved connection reference but may never provide a URL, hostname, secret, or authorization header.
- Never include credentials in operation payloads, prompts, logs, audit details, exception text, or persisted tool results.
- Support rotation, revocation, key-version migration, and least-privilege access to credential decryption.
- OAuth integrations must bind state/PKCE and callback completion to the initiating organization and user; refresh tokens must receive the same encryption and audit treatment.

## Outbound HTTP security

- Resolve a trusted connection by `(organization_id, target_ref)`; reject unknown or cross-tenant references before network I/O.
- Use HTTPS, exact hostname allowlists, bounded timeouts, request/response byte limits, no automatic redirects, and `trust_env=False`.
- Reject IP-literal destinations and non-public DNS answers for public SaaS integrations.
- DNS preflight alone does not prevent DNS rebinding. Production must enforce outbound network/egress policy at the runtime or network layer, and should use a transport that binds the validated destination to the actual connection where feasible.
- Treat timeouts or malformed responses after a side-effecting request as ambiguous outcomes. Preserve provider idempotency references and quarantine rather than blindly retrying.

## Inbound webhooks

- Expose provider-specific FastAPI webhook routes or a generic signed-event ingress.
- Resolve the tenant from a registered endpoint/connection identifier, then verify the signature using that tenant's secret; never trust a tenant ID supplied only in the event body.
- Validate timestamp/replay windows, event IDs, payload size, content type, and provider signature before accepting an event.
- Persist the accepted event and durable work item transactionally. Acknowledge only after durable acceptance; process asynchronously through the database-backed worker.
- Enforce per-tenant rate limits and event idempotency. Keep raw webhook bodies only when required and under an explicit retention policy.

## Scheduling and background execution

PostgreSQL/Supabase remains the durable source of truth for queued work, retries, leases, and operation state. APScheduler may trigger bounded polling inside FastAPI. It is not a durable queue. Celery/Redis are not mandatory and should be introduced only if measured throughput or workload isolation requires them.

## external integration provider compatibility boundary

- external integration provider is optional and is never a mandatory middleware or data path.
- Existing registry rows without an explicit provider may retain the legacy external integration provider interpretation during a controlled compatibility period.
- New integration definitions must declare their provider and target reference explicitly.
- No implicit fallback from API, MCP, or local execution to external integration provider is permitted.
- Existing external integration provider workflows must be migrated only with an explicit plan and per-tenant verification; do not delete or disable customer workflows automatically.

## Implementation gates

1. Recover the seven exact historical baseline migrations before any canonical database migration.
2. Decide the managed KMS/Vault mechanism and threat model; do not invent an application encryption scheme without key-management and rotation design.
3. Design and review RLS, grants, tenant uniqueness, and service-role RPC boundaries.
4. Add integration-connection CRUD APIs with manager/owner authorization and immutable audit events.
5. Add credential encryption/decryption, rotation, revocation, and no-secret-logging tests.
6. Add cross-tenant isolation tests for connection lookup, webhook signature selection, OAuth callback state, and provider dispatch.
7. Add HTTPX adapter tests for redirect rejection, DNS/egress restrictions, response limits, timeouts, and ambiguous side effects.
8. Replay all exact baseline and feature migrations on disposable PostgreSQL/Supabase, then staging.
9. Obtain explicit approval before applying migrations or enabling any production integration.

## Current implementation gap

The repository already has tenant-keyed API/MCP target catalogs, fixed-host validation, server-side secrets, bounded HTTPX requests, and provider routing. These are useful controlled-runtime foundations. However, the current environment-variable catalogs do not provide self-service connection management, managed credential storage, OAuth lifecycle, tenant-managed webhook secrets, or production egress enforcement. Those capabilities must not be claimed as complete.

No database migration, credential migration, live integration activation, or deployment is performed by this design document.
