# Credential Vault Architecture Decision — Tenant Integration Secrets

Date: 2026-12-01
Status: Proposed design; no runtime implementation or database migration.
Scope: DANG Core Python-native backend and tenant-managed integrations.

## Decision summary

Introduce a provider-neutral Python Credential Vault boundary before implementing tenant self-service integrations. The application must never depend directly on one cloud KMS SDK from AgentCore, tool adapters, or API handlers.

The Vault owns credential encryption/decryption, key-version metadata, rotation, and revocation. PostgreSQL/Supabase stores tenant-scoped ciphertext and non-secret metadata only. The encryption key-encryption key (KEK) must be held outside the database and outside source control.

No KMS vendor is selected by this ADR. Production deployment must choose and validate a supported KMS/Vault implementation. Self-hosted deployments must supply an external secret/key-management mechanism or an explicitly configured operator-managed key file/secret mount with documented backup and rotation; silently generating an ephemeral key at process startup is forbidden.

## Threat boundaries

- Tenant users, model output, tool arguments, provider responses, webhook bodies, and integration metadata are untrusted.
- FastAPI and approved Python workers are trusted execution boundaries only after authentication, tenant authorization, and policy checks.
- PostgreSQL is durable storage but is not a trusted plaintext-secret store.
- Redis/Celery transports task references only; never put credential plaintext, ciphertext, or decrypted provider headers into task payloads.
- Logs, traces, exceptions, audit rows, prompts, model context, operation payloads, and tool results are never credential stores.
- A compromised application process with decryption permission may access credentials in memory; mitigate with least-privilege workload identity, narrow decrypt scope, short plaintext lifetime, and restricted worker roles.

## Proposed Python contracts

Place provider-neutral contracts under `apps/api/src/dang/security/credentials/` (create only when implementation is authorized):

- `CredentialVault`: `encrypt(tenant_id, connection_id, credential_type, plaintext) -> EncryptedCredential`; `decrypt(..., encrypted_record) -> SecretBytes`; `rotate(...)`; `revoke(...)`.
- `KeyProvider`: wrap/unwrap a per-credential data-encryption key (DEK) using a KEK; expose key ID and immutable key version.
- `EncryptedCredential`: versioned envelope containing algorithm identifier, key-provider ID, KEK key version, wrapped DEK, nonce, ciphertext, authentication tag (or AEAD-packed ciphertext), and non-secret format version.
- `CredentialReference`: tenant ID + connection ID + credential ID; no plaintext and no secret-bearing repr/string conversion.
- Provider adapters: cloud KMS/Vault implementations behind the same Python interface; no workflow-platform or low-code adapters.

The interface must be async where provider SDK/network calls can block. Use a thread offload only for a synchronous SDK that has no supported async client. Do not make network KMS calls inside database transactions.

## Cryptographic envelope

Preferred construction:

1. Generate a fresh random 256-bit DEK per credential version.
2. Encrypt the credential with an authenticated-encryption algorithm (AES-256-GCM or an equivalently reviewed AEAD implementation) using a unique nonce for that DEK.
3. Bind immutable context as AEAD associated data: format version, tenant UUID, connection UUID, credential UUID, provider identifier, and credential type.
4. Wrap the DEK with the external KEK using the KMS/Vault provider; store only the wrapped DEK and ciphertext envelope.
5. On decrypt, verify tenant/connection/credential context before unwrapping; authenticate AEAD before returning plaintext.
6. Keep plaintext only in a short-lived secret container/in-memory scope, then release references promptly. Never cache decrypted credentials across tenants or requests.

Do not invent a home-grown cipher, reuse nonces, or use unauthenticated encryption. The exact Python cryptographic library and KMS SDK must be selected through dependency and deployment review before implementation.

## Storage model (design only; migration blocked)

A future tenant-scoped connection/credential schema should separate connection metadata from secret material.

Connection metadata (non-secret):
- immutable connection UUID and organization UUID
- provider and stable target reference
- normalized endpoint/hostname policy and allowed operation bindings
- connection lifecycle state: pending, active, degraded, revoked
- created_by/updated_by, timestamps, optimistic version
- OAuth grant metadata without access/refresh-token values
- audit correlation identifiers

Credential envelope (secret ciphertext only):
- credential UUID, organization UUID, connection UUID
- credential purpose/type and provider
- envelope format version and algorithm
- KMS/Vault provider reference, KEK key version
- wrapped DEK, nonce, ciphertext/tag
- credential version, created/rotated/revoked timestamps
- optional expiry metadata, never token plaintext

Required database protections:
- composite tenant ownership constraints and unique target references per tenant
- RLS on every tenant-visible table; service-only secret operations through narrowly scoped server RPCs
- no browser select/insert/update privileges for secret envelopes
- no generic unscoped service-role query path
- immutable audit event for create, rotate, revoke, failed decrypt, and access-policy denial
- schema and grants validated on disposable PostgreSQL 17 before any canonical migration

The seven missing historical baseline migration sources remain a hard prerequisite. Do not create or apply these tables on the canonical project until source recovery and ordered migration validation are complete.

## Runtime access protocol

1. Authenticate the user and resolve active organization membership server-side.
2. Authorize the requested connection operation using the actor's current role and connection policy.
3. Resolve connection by tenant + connection ID; reject cross-tenant references before any key operation.
4. Fetch ciphertext and immutable metadata; validate state, version, provider and endpoint policy.
5. Request narrowly scoped DEK unwrap from KeyProvider using workload identity; deny if key version or tenant binding is inconsistent.
6. AEAD-decrypt with associated data; do not return plaintext from the Vault to API response, model, planner, or task queue.
7. Construct provider request headers in the integration adapter's local call scope; redact headers and bodies from all observability.
8. Clear references and emit a secret-free audit outcome. Do not log plaintext, ciphertext, wrapped keys, authorization headers, refresh tokens, or exception strings from provider SDKs without sanitization.

## Rotation, revocation, and failure handling

- Credential rotation creates a new immutable credential version; never overwrite history in place.
- KEK rotation re-wraps DEKs without requiring provider credential reauthorization when the KMS supports safe rewrap; record old/new key versions.
- Provider-token refresh is separate from KEK rotation and must use provider-specific concurrency control to prevent refresh-token races.
- Revocation marks the connection/credential unusable before asynchronous ciphertext/key cleanup; execution must fail closed immediately.
- A failed or ambiguous OAuth refresh must quarantine the connection and require reconciliation; never retry a consumed refresh token blindly.
- KMS unavailable, unknown key version, AEAD authentication failure, tenant-context mismatch, or revoked connection => deny execution and produce a secret-free audit event.
- Backups must preserve ciphertext and the corresponding KMS key-recovery process; database backup alone is insufficient.

## Required tests before production

- AEAD tampering, nonce uniqueness, wrong associated data, wrong tenant/connection/credential, unknown key version.
- Cross-tenant lookup and decrypt denial at API, repository, RPC, and worker boundaries.
- No plaintext/ciphertext/header leakage in logs, traces, exceptions, prompts, task payloads, audit rows, or tool results.
- Key rotation, credential rotation, revoke-during-execution, KMS outage, restore-from-backup, and concurrent OAuth refresh.
- RLS/grant tests on disposable PostgreSQL 17, including direct browser-role attempts.
- Live KMS integration tests with non-production keys and explicit allow/deny evidence.

## Implementation gates

1. Recover and provenance-check the seven authoritative baseline migration files.
2. Select a KMS/Vault provider for managed hosting and a documented key-provider strategy for self-hosted installs.
3. Select and pin the Python AEAD library and provider SDK; complete dependency, threat-model, and operational review.
4. Implement provider-neutral Python contracts and unit tests without changing production schema.
5. Implement tenant connection schema/RLS/RPCs only after the migration gate clears.
6. Implement connection CRUD, Vault adapters, OAuth lifecycle, signed webhook ingress, and audit as separate testable Python modules.
7. Validate on disposable PostgreSQL 17, then staging; obtain explicit approval before canonical migration or live integration activation.

## Current decision

**Architecture direction accepted for design; implementation is not authorized by this document.** Existing `SecretStr` and environment-managed `DANG_API_SECRET_*` / `DANG_MCP_SECRET_*` values are bootstrap secret handling, not a Credential Vault. No KMS integration, encryption-at-rest for tenant credentials, OAuth lifecycle, or tenant webhook signing lifecycle is claimed to exist.

This document changes no runtime code, dependency, schema, production data, deployment, or live credential.
