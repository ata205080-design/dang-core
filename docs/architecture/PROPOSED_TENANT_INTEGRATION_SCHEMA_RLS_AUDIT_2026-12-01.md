# Proposed Tenant Integration Schema, RLS, and Audit Contract

Date: 2026-12-01
Status: **Design proposal only — not a migration or implementation**
Repository: `ata205080-design/dang-core`
Scope: Python-native tenant-managed integrations, credentials, OAuth grants, inbound webhooks, and immutable lifecycle audit.

## 1. Purpose and hard constraints

This proposal refines the existing Phase 148 connection design and the 2026-12-01 Credential Vault decision. It does not assert that any table below exists. Names and columns are proposed logical contracts pending recovery of the seven authoritative baseline migration sources and inspection of the canonical database schema.

- PostgreSQL/Supabase is the durable source of truth.
- FastAPI and trusted Python workers are the only application execution boundaries for secrets and provider calls.
- Tenant and actor identity are derived server-side from verified authentication and active membership. Never trust tenant, actor, role, or approval identity supplied by a model, tool argument, webhook body, or browser payload.
- Browser roles never read or write credential envelopes, OAuth token material, webhook signing secrets, or internal audit payloads.
- Redis/Celery carries immutable record references and bounded non-secret task metadata only; it is not durable business state.
- All workflows, provider adapters, webhooks, retries, and scheduling remain Python-native. No low-code automation provider, adapter, relay, or runtime is permitted.
- All untrusted input is schema-validated and bounded; authorization is deny-by-default.
- No canonical database DDL, migration, production data, or credentials are changed by this proposal.

## 2. Proposed logical data model

Use UUID primary keys and UTC timestamps. Every tenant-owned child row carries `organization_id` even when it also carries a parent ID. Enforce tenant consistency with composite foreign keys, not only application-side checks.

### 2.1 `integration_connections` — non-secret connection metadata

Suggested fields:
- `id` UUID primary key
- `organization_id` UUID not null
- `provider_key` normalized provider identifier (e.g. github, slack, generic_api)
- `connection_key` tenant-stable user-facing key / target reference
- `display_name` bounded label
- `endpoint_origin` normalized HTTPS origin where applicable; no arbitrary path unless provider contract requires it
- `allowed_operations` validated provider operation identifiers, never executable code
- `status` enum/check: pending, active, degraded, revoked, deleting
- `created_by`, `updated_by` authenticated actor UUIDs
- `created_at`, `updated_at`, `revoked_at`
- `version` positive integer for optimistic concurrency

Constraints:
- Unique `(organization_id, connection_key)`.
- Unique `(organization_id, provider_key, connection_key)` if provider namespace is part of the stable key.
- Composite unique key `(organization_id, id)` for tenant-safe child references.
- Reject status transitions that reactivate revoked/deleting records without a new explicit reauthorization flow.
- Endpoint changes are security-sensitive: require revalidation, version increment, and audit.

### 2.2 `integration_credentials` — encrypted envelope versions only

One row per immutable credential version; no plaintext token/password/API key columns.

Suggested fields:
- `id` UUID primary key
- `organization_id`, `connection_id` with composite FK to the same tenant's connection
- `credential_kind` bounded identifier (api_key, oauth_access, oauth_refresh, webhook_signing, etc.)
- `version` monotonically increasing per connection + credential kind
- `envelope_format_version`, `aead_algorithm`
- `key_provider`, `kek_key_reference`, `kek_key_version`
- `wrapped_dek`, `nonce`, `ciphertext`, optional `auth_tag` if not packed into ciphertext
- `state`: active, superseded, revoked, unavailable
- `expires_at`, `created_at`, `revoked_at`; expiry is metadata, not token content

Constraints:
- Unique `(organization_id, connection_id, credential_kind, version)`.
- At most one active credential version per `(organization_id, connection_id, credential_kind)`, enforced with a partial unique index where supported.
- Composite FK ensures the credential's organization matches its connection.
- No browser SELECT/INSERT/UPDATE/DELETE grants. Access only through narrow server-side repository/RPC path.
- AEAD associated data binds organization, connection, credential ID, provider, and format version.
- Never put plaintext, ciphertext, wrapped DEKs, or key references in prompts, Celery payloads, logs, traces, audit details, or tool results.

Credential envelope cryptography and key custody follow `CREDENTIAL_VAULT_ARCHITECTURE_DECISION_2026-12-01.md`. A KMS/Vault provider and Python crypto dependency remain unselected.

### 2.3 `integration_oauth_grants` — OAuth lifecycle metadata

Suggested fields:
- `id`, `organization_id`, `connection_id`
- `provider_key`, `provider_subject_ref` (non-secret external account identity, bounded)
- `initiated_by`, `authorized_by`
- `state_hash` (hash of one-time state, never raw state)
- `pkce_verifier_credential_id` referencing encrypted credential storage where needed; never store verifier plaintext here
- `scopes` normalized allowlisted array
- `status`: initiated, callback_received, active, refresh_pending, reauth_required, revoked, failed
- `created_at`, `expires_at`, `authorized_at`, `last_refresh_at`, `revoked_at`
- `version` for compare-and-swap refresh transitions

Constraints and behavior:
- One-time state is random, high entropy, tenant/user/provider-bound, short-lived, and consumed exactly once.
- Callback verifies state hash, initiating actor, organization membership, redirect URI, provider, and PKCE before token exchange.
- Access and refresh tokens live only as encrypted credential versions.
- Refresh uses a per-grant lock/lease or compare-and-swap version to prevent refresh-token rotation races.
- Ambiguous refresh outcomes quarantine the grant as `reauth_required`; do not blindly retry a possibly consumed refresh token.
- OAuth callback never trusts organization or actor IDs from query/body parameters.

### 2.4 `integration_webhook_endpoints` — registered ingress identity

Suggested fields:
- `id`, `organization_id`, `connection_id`
- `provider_key`, `endpoint_key` (unguessable public route identifier; not an authorization secret)
- `signing_credential_id` referencing encrypted credential envelope
- `status`: pending, active, disabled, revoked
- `accepted_event_types` allowlisted identifiers
- `created_at`, `updated_at`, `last_event_at`
- `version`

Constraints and behavior:
- Unique `endpoint_key`; composite tenant FK to connection.
- Public endpoint key identifies the registered endpoint only; signature verification remains mandatory.
- Resolve tenant and signing credential from the registered endpoint record, never from webhook body tenant fields.
- Verify provider-specific signature over the exact raw request bytes before parsing untrusted JSON.
- Enforce timestamp tolerance/replay window, content type, request byte limit, event type allowlist, and provider-specific canonicalization rules.
- Secret rotation supports overlapping old/new signing keys only for an explicitly bounded transition window, with audit.

### 2.5 `integration_webhook_events` — durable idempotent event inbox

Suggested fields:
- `id`, `organization_id`, `endpoint_id`
- `provider_event_id`, `event_type`, `received_at`
- `payload_digest`, `payload_json` only if policy permits bounded, minimized payload retention
- `signature_verified_at`, `provider_timestamp`
- `processing_state`: accepted, queued, processing, processed, retryable, dead_letter, rejected
- `attempt_count`, `next_attempt_at`, `processed_at`, `last_error_code` (sanitized code only)
- `lease_owner`, `lease_expires_at`, `fencing_token`, `version`

Constraints and behavior:
- Unique `(organization_id, endpoint_id, provider_event_id)` for provider event deduplication.
- Accept event and create durable work/outbox reference in one DB transaction; acknowledge only after commit.
- Store only the minimum payload needed. Never persist signature headers, authorization headers, secrets, or unsanitized provider errors.
- Worker claims are fenced and tenant-scoped; each attempt rechecks connection status, provider policy, and current authorization before side effects.
- Duplicate deliveries return the previously accepted event outcome without scheduling duplicate business effects.

### 2.6 `integration_audit_events` — append-only security record

Suggested fields:
- `id` UUID, `organization_id` UUID
- `actor_type`: user, service, worker, system
- `actor_id` nullable UUID for system actions
- `action` allowlisted event code (connection.created, credential.rotated, oauth.revoked, webhook.signature_rejected, etc.)
- `resource_type`, `resource_id`, `resource_version`
- `correlation_id`, `request_id`, `operation_id`
- `outcome`: success, denied, failed, ambiguous
- `reason_code` sanitized stable code
- `created_at`
- optional `safe_metadata` JSON with strict allowlist and size limit

Immutability:
- Application roles receive INSERT only through a narrow server-side function; no UPDATE/DELETE.
- Add a trigger rejecting mutation as defense in depth; database owner remains a privileged trust boundary.
- Audit payloads must not contain credentials, ciphertext, signatures, raw webhook bodies, prompt text, or provider response bodies.
- Audit reads are tenant-scoped and role-limited; security administrators may have a separately controlled cross-tenant operational view with audited access.
- Append-only semantics and export/retention controls require independent backup and integrity monitoring.

## 3. Tenant isolation, RLS, and database grants

RLS is required on every tenant-visible table listed above. Exact policies must be reconciled with the recovered historical baseline and actual Supabase roles before implementation.

Policy principles:
1. Enable and force RLS where supported for tenant data tables.
2. Browser `anon` and `authenticated` roles may read only explicitly safe connection metadata for active organization membership; they cannot access credentials, OAuth grants, signing secrets, raw event inboxes, or internal audit details.
3. No browser role may directly mutate connection lifecycle. Mutations go through authenticated FastAPI endpoints or narrowly scoped server RPCs.
4. Server-side identity is derived from verified JWT + active membership. Do not accept `organization_id`, `actor_id`, or role as trusted RPC arguments without independently validating them.
5. Every child query uses both organization and parent ID. Composite FKs enforce tenant consistency even if a buggy caller omits a predicate.
6. Service-role access bypasses RLS; therefore isolate it behind a minimal repository/RPC boundary, never expose it to clients, and test that no generic service-role route accepts arbitrary tenant IDs.
7. Workers receive only operation/event IDs. They reload tenant context and current policy from PostgreSQL before processing.

Suggested server-side RPC boundaries (names are illustrative, not implemented):
- `create_integration_connection`
- `transition_integration_connection`
- `store_credential_envelope`
- `activate_credential_version`
- `revoke_integration_credential`
- `consume_oauth_state`
- `claim_webhook_event`
- `append_integration_audit_event`

Each function must validate actor/service identity, tenant membership or workload identity, parent-child tenant binding, allowed state transition, optimistic version, and idempotency key. Avoid a generic arbitrary-table RPC.

## 4. Application authorization matrix

The following is a proposed baseline; map it to the actual DANG role/permission contract before implementation.

| Action | Owner | Admin | Manager | Operator | Viewer |
|---|---:|---:|---:|---:|---:|
| View safe connection metadata | Yes | Yes | Yes | Policy-limited | Policy-limited |
| Create/update connection | Yes | Yes | Policy-limited | No | No |
| Start OAuth authorization | Yes | Yes | Policy-limited | No | No |
| Rotate/revoke credentials | Yes | Yes | No by default | No | No |
| Manage webhook endpoint | Yes | Yes | Policy-limited | No | No |
| View security audit metadata | Yes | Yes | Limited | No | No |
| Execute an approved integration operation | Policy | Policy | Policy | Policy | No |

Authorization is evaluated server-side for every request and again at execution time for queued work. UI visibility is not an authorization control. Sensitive actions require recent authentication or explicit approval according to organization policy.

## 5. Idempotency, concurrency, and lifecycle

- Connection mutations accept a caller idempotency key scoped to tenant + actor + operation; persist a request digest and result reference, not secrets.
- Optimistic `version` checks prevent lost updates. State transitions are explicit and validated.
- Credential rotation creates a new immutable version; activation and supersession are atomic.
- Revocation takes effect immediately in the authorization/dispatch path before asynchronous cleanup.
- OAuth refresh and webhook secret rotation use serialized/fenced transitions.
- Webhook event deduplication is enforced by a database unique constraint, not Redis.
- Outbox and worker claims use database leases and monotonically increasing fencing tokens. Redis is transport only.
- On uncertain provider side effects, record an ambiguous outcome and reconcile; never blindly replay a non-idempotent request.

## 6. Egress and provider execution

- Resolve a connection by server-derived tenant + stable connection ID; reject cross-tenant references before decrypting or making network requests.
- Provider adapters are dedicated Python modules under `tools/integrations/<provider>/`, using async HTTPX clients.
- Restrict provider, hostname, port, path, method, operation, and request schema through server-owned policy. Model output may select only registered operation identifiers and validated arguments.
- Enforce DNS/IP destination restrictions at connection time, not only preflight. Redirects are disabled unless a provider-specific reviewed contract explicitly allows a safe redirect.
- Apply bounded connect/read/write/pool timeouts, response size caps, per-tenant rate limits, and sanitized error mapping.
- Decrypt only immediately before the outbound request; never expose credentials to Planner, LLM context, Celery payload, or generic tool result.

## 7. Mandatory verification matrix before implementation is considered production-ready

### Database and RLS (disposable PostgreSQL 17 first)
- Cross-tenant SELECT/INSERT/UPDATE/DELETE denial for every table.
- Composite-FK rejection when organization_id does not match parent connection/endpoint.
- Browser role cannot read credential envelope, OAuth token references, webhook signing secret, or audit internals.
- No direct browser mutation of connection, credential, grant, endpoint, or event lifecycle.
- Audit UPDATE/DELETE denied; only approved server path can append.
- RPC rejects spoofed tenant/actor, inactive membership, wrong role, stale version, revoked connection, and reused idempotency key with a different request digest.
- Service-role repository boundary tests ensure tenant filters cannot be omitted by callers.

### Credential and OAuth
- AEAD tampering and wrong associated-data tenant/connection/credential all fail closed.
- Unknown/revoked key versions and KMS outage deny decrypt.
- No secret leakage in logs, traces, prompts, task payloads, audit rows, exceptions, or API responses.
- OAuth state replay, wrong user, wrong tenant, wrong provider, wrong redirect URI, invalid PKCE, and callback duplication are rejected.
- Concurrent refresh cannot overwrite a newer token version; ambiguous refresh requires reauthorization.

### Webhook and workers
- Invalid signature, stale timestamp, replay, unknown endpoint, disallowed event type, oversized body, and duplicate provider event are rejected or deduplicated.
- Tenant is resolved from registered endpoint, not body.
- Event persistence and outbox insertion are atomic.
- Concurrent workers cannot own the same live lease; stale fencing token cannot commit.
- Retry/dead-letter and ambiguous side-effect handling are deterministic and auditable.

### Operational and egress
- Live allowed and blocked destination probes validate connection-time enforcement.
- KMS/key backup and restore exercise proves decryptability after recovery without exporting plaintext.
- Worker shutdown, lease expiry, retry, and crash recovery are tested independently from API lifecycle.

## 8. Blocking prerequisites and implementation order

1. Recover the seven authoritative historical baseline migration files byte-for-byte from the original workspace or a verified backup. Do not reconstruct from schema snapshots.
2. Verify provenance and compare each recovered file with the canonical migration history.
3. Replay the complete ordered migration chain on disposable PostgreSQL 17 and run all SQL/RLS contract tests.
4. Inspect the actual canonical schema and role/grant inventory read-only; reconcile this proposal with existing tables and policies to avoid duplicate or conflicting objects.
5. Select the KMS/Vault provider and Python AEAD dependency; complete key custody, backup, rotation, and self-hosted deployment review.
6. Implement repositories and server-side authorization contracts with unit tests before schema changes.
7. Implement schema/RLS/RPCs only in disposable environments first.
8. Implement Python FastAPI CRUD, Credential Vault, OAuth lifecycle, signed webhook ingress, Celery tasks, and provider adapters in separately testable increments.
9. Require security review and complete regression evidence before staging activation.
10. Obtain explicit user approval before any canonical Supabase migration, production credential activation, or deployment.

## 9. Current status statement

This file is a proposed logical schema and security contract only. It does not prove that these tables, RLS policies, grants, RPCs, or APIs exist. It adds no SQL migration and makes no production database change. The seven missing authoritative baseline sources remain a release blocker. AgentCore remains disconnected from Durable Run until the approval-specific durable lifecycle is fully implemented and tested.
