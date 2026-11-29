# Phase 123 — Billing and Account Privacy Safety Audit

Date: 2026-11-29
Repository: ata205080-design/dang-core
Audited branch HEAD before report: cd8154d862b7893e1ddc2ec100df47830ead7e2c

## Scope

Read-only review of billing API, usage ledger service, Google Play verification, RTDN receiver/processor, privacy deletion API, resource manifest, deletion adapters, worker, and finalizer. No runtime source, database, credentials, or production settings were changed. Tests were not executed.

## Billing findings

### Implemented controls

- Billing usage API authenticates the user and resolves active organization membership before recording usage.
- Usage recording passes organization scope and an idempotency key to a server-side RPC; pricing and atomic ledgering are explicitly delegated to SQL.
- Google Play purchase activation requires authenticated organization membership and owner/admin role.
- Purchase verification calls the Google Play Developer API server-side; the raw purchase token is not logged, returned, or persisted by the verifier.
- Subscription activation validates that the verified event matches the requested organization/product and persists the result through an atomic RPC.
- Purchase acknowledgement is attempted only after the subscription state has been persisted and is entitled.
- RTDN push endpoint bounds request size, authenticates Pub/Sub OIDC identity, validates payload and publish time, and only returns success after processor completion.
- RTDN processor re-fetches current subscription state from Google Play instead of treating notification payload as authoritative entitlement state.
- Notification ordering and terminal event handling are represented in the processor and delegated to SQL ordering logic.

### Billing gates still required

1. Recover canonical SQL migrations/RPC definitions and verify ledger atomicity, uniqueness constraints, entitlement transitions, idempotency replay/conflict behavior, and organization binding.
2. Confirm the full plan catalog, currency/tax rules, credit debit/refund semantics, proration, cancellation, grace-period policy, and customer-facing receipts.
3. Add disposable-environment integration tests for duplicate purchase tokens, token reassignment across organizations, stale/out-of-order RTDN events, acknowledgement retries, revoked/expired subscriptions, and usage idempotency conflicts.
4. Verify Google Play package name, service account permissions, Pub/Sub OIDC audience/service account, RTDN topic subscription, and production secrets in a staging environment before enabling billing.
5. The google_play optional dependency group must be installed in the deployed environment; otherwise Google authentication/verification cannot initialize.

## Account privacy/deletion findings

### Implemented controls

- Account deletion request/status endpoints authenticate the user and do not accept a user ID from the caller as the deletion target.
- Deletion execution is disabled by default unless explicitly enabled.
- Executor requires an exact adapter set matching the code-level deletion manifest; missing or unexpected adapters stop construction.
- Every resource is inventoried before any destructive operation.
- Preflight blockers and resource-level block dispositions stop deletion before destructive steps.
- Delete/anonymize actions are bounded by the inventoried record count and followed by verification.
- Resource steps have timeouts and lease heartbeats.
- Auth identity deletion is a two-phase finalization: a lease-protected marker precedes Auth Admin deletion, and a recovery path handles the crash window before request completion.
- Retained resources require a documented retention basis.

### Critical privacy/data-inventory gate

The current code-level manifest names ten resource groups:
- profile
- user_settings
- personal_conversations
- organization_memberships
- organization_ownership
- organization_conversations
- storage_ownership
- agent_run_attribution
- audit_actor_attribution
- tenant_creator_attribution

This is a reviewed code manifest, not proof that every current/future data store is covered. The canonical SQL implementations for inventory, mutation, verification, preflight, and finalization must be recovered and compared against the actual schema. In particular, verify billing ledger/subscription/purchase binding data, knowledge documents/chunks/embeddings, connector OAuth/secret references, API credentials, automation state, audit records, and backups/retention obligations. Some resources may need retain or anonymize dispositions rather than deletion; legal/accounting retention must be explicitly justified.

Do not infer that a resource is safely deleted merely because a manifest key exists. SQL inventory and verification RPCs must prove exact coverage and expected counts.

## Operational separation

- Google Play RTDN is a push endpoint and relies on correctly configured Pub/Sub delivery/retry.
- Knowledge ingestion has a standalone polling worker.
- Account deletion has a worker runner loop.
- Operation execution has a protected internal batch endpoint; no autonomous scheduler was verified for it.
- Deployment runbooks must treat these as separate processes/triggers with independent health, retries, alerts, and credentials.

## Required gates before commercial launch

1. Recover the exact canonical historical migrations and all referenced SQL functions.
2. Reconcile billing and deletion manifests against the complete schema and storage inventory.
3. Run security-focused integration tests against a disposable Supabase project with realistic multi-tenant fixtures.
4. Validate Play Billing and RTDN end-to-end in a closed testing track.
5. Exercise account deletion in a disposable project, including crash/retry/lease-loss cases and retained-resource proofs.
6. Verify operational schedules, monitoring, dead-letter/manual-review paths, and credential rotation.
7. Only then enable production billing or deletion workers.

## Safety status

- No database or storage mutation.
- No Google Play purchase, acknowledgement, RTDN subscription, or production secret changed.
- No account deletion worker enabled or run.
- No merge, release, or deployment.
- Tests not run; this is a source audit, not a launch certification.
