# Account deletion worker

## Current state

The request API, service-role queue RPCs, lease heartbeat, bounded retry policy, manual-review queue, inventory-first execution engine, concrete Supabase Auth Admin finalizer, and ten manifest-pinned Supabase resource adapters are implemented in the feature branch. The executor remains disabled by default (`execution_enabled=False`); the concrete adapter factory exists, but no production worker process or schedule is deployed. The new SQL RPCs and adapters are source-only until the full baseline and release gates are satisfied.

## Processing contract

1. A trusted worker first runs `recover_account_deletion_finalization()` to complete any request whose Auth identity was deleted but whose terminal status update was interrupted.
2. The worker claims one request through `claim_account_deletion_request()`.
3. Before resource inventory or mutation, the worker calls the service-role-only `inspect_account_deletion_preconditions()` RPC. It blocks deletion for organization creator transfer, last-owner transfer (including suspended sole-owner memberships), organization conversation handoff, or unresolved Storage ownership.
4. The queue issues a random lease token with a five-minute expiry. Every resource step renews the lease before and after execution. A stale worker stops immediately and must not retry using a lost token.
5. All resource adapters inventory first. Each adapter declares a stable resource key, record count, and disposition: `delete`, `anonymize`, `retain`, or `block`.
6. Retained resources must carry a non-empty retention basis. Financial ledger, tax, fraud, and legally required audit records must never be deleted merely because an account is closed.
7. A `block` result stops the request after the complete inventory and before the first mutation. This is required for sole-owner organizations, unresolved organization conversations, unknown Storage ownership, or missing policy decisions.
8. Delete/anonymize operations receive the inventory count, must be idempotent, and must report an affected count between zero and the inventory count.
9. Every adapter verifies its result. The Auth finalizer is called only after every resource verifies successfully.
10. The database preflight checks live FK-sensitive ownership before any resource operation. The finalizer records `finalization_started_at` under the active lease, then deletes the identity through the Supabase Auth Admin API using a server-only service-role credential. The executor marks the request completed only after the Auth identity's FK has set `user_id` to NULL.
11. If the process crashes after Auth deletion but before completion, the next worker run completes the request through the recovery RPC. A request with a NULL user ID but no finalization marker is deliberately not auto-completed and requires manual reconciliation.
12. A safety/verification failure is sent to manual review. Timeouts and transient adapter errors use bounded retry. A lost lease is never retried by the stale worker. A request whose identity has already disappeared is never re-queued with a NULL user ID.

## Required adapter coverage before enabling execution

The exact resource list must be reconciled against the complete database baseline migrations and deployed schema. At minimum, review and explicitly map:

- identity and authentication profile data;
- user settings and personal conversations/messages;
- organization memberships, ownership transfer, and tenant-owned records;
- knowledge documents, embeddings, ingestion jobs, and private Storage objects;
- agent runs and conversation memory;
- audit/security events and fraud-prevention records;
- billing subscriptions, purchase bindings, usage records, invoices, and immutable ledger entries (only after billing migrations are deployed);
- connected providers, exports, processor-side copies, logs, and backups.

Do not infer table names or foreign-key behavior from feature migrations alone. The repository is missing the exact SQL source for seven already-applied baseline migrations, and the live canonical database does not yet contain the later billing or deletion-request tables. The resource inventory is therefore not complete.

## Identity finalization and recovery invariant

The finalizer and recovery SQL migration now implement the crash-safe sequence:

- `begin_account_deletion_finalization(request_id, lease_token)` writes the marker only for the currently leased request and only when the Auth identity still exists.
- `SupabaseRestClient.delete_auth_user()` calls the Supabase Auth Admin endpoint with the server-only service-role credential; 404 is treated as idempotent success.
- `complete_account_deletion_finalization()` marks the request completed only after the Auth FK has set `user_id` to NULL.
- `recover_account_deletion_finalization()` completes only requests with both `user_id IS NULL` and a non-null finalization marker. It does not silently complete unrelated or externally deleted identities.
- `retry_account_deletion_request()` refuses to requeue a request after the Auth identity has disappeared.

The sequence has disposable SQL and Python tests, but still requires an end-to-end integration test with a disposable Supabase Auth project before production enablement.

## Deployment and secrets

- Run the worker as a separate trusted backend process, not in the mobile client or public API request path.
- Use a dedicated least-privilege server-side credential from the deployment secret manager. Never expose the Supabase service-role key to the app, logs, or repository.
- Keep the worker disabled until every required adapter, finalizer, retention policy, and recovery path has passed integration tests against a disposable database and isolated storage account.
- Do not run the new migrations against the canonical Supabase project until the full migration baseline, backup/PITR, and rollback/recovery plan are verified.

## Release gates

- [ ] Restore and verify the complete initial schema migration chain (seven exact baseline files).
- [ ] Produce a table/foreign-key/storage inventory from the deployed schema.
- [ ] Approve the per-resource delete/anonymize/retain/block policy.
- [ ] Implement and test every required adapter, including organization-owner handling.
- [ ] Implement explicit organization creator/last-owner transfer (including suspended sole-owner memberships) and organization conversation handoff workflows; until then the database preflight must block these cases.
- [ ] Verify Storage ownership metadata for every bucket before relaxing the Storage blocker.
- [ ] Test Auth Admin deletion and crash recovery against a disposable Supabase Auth project.
- [ ] Test retries, stale leases, partial failure, duplicate delivery, and process restart.
- [ ] Verify deletion across primary DB, object storage, processors, logs, and backup expiry.
- [ ] Review jurisdiction-specific retention and account-deletion disclosures.
- [ ] Enable the worker only after explicit production release approval.


## Concrete resource adapter behavior

The manifest adapters now use three service-role-only RPCs: `inventory_account_deletion_resource`, `mutate_account_deletion_resource`, and `verify_account_deletion_resource`. Personal conversations and their messages are deleted; memberships are removed only after owner preflight; profile/settings are deleted; agent-run summaries/metadata and audit details are redacted while preserving event/run metadata; tenant agents and knowledge documents are preserved with `created_by` anonymized. Organization creator/last-owner, organization conversations, and any user-owned or unowned Storage objects return `block`. Each mutation rechecks the global preflight and refuses a record count that grew after inventory. The factory registers exactly the ten keys in the reviewed manifest.
