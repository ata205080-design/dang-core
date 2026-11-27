# Account deletion worker

## Current state

The request API, service-role queue RPCs, lease heartbeat, bounded retry policy, manual-review queue, and Python execution engine are implemented. The executor is deliberately disabled by default (`execution_enabled=False`). No resource adapters, worker process, or production schedule are registered by this change. A request therefore cannot trigger destructive work merely because the engine exists.

## Processing contract

1. A trusted worker claims one request through `claim_account_deletion_request()`.
2. The queue issues a random lease token with a five-minute expiry. Every resource step renews the lease before and after execution. A stale worker stops immediately and must not retry using a lost token.
3. All resource adapters inventory first. Each adapter declares a stable resource key, record count, and one disposition: `delete`, `anonymize`, or `retain`.
4. Retained resources must carry a non-empty retention basis. Financial ledger, tax, fraud, and legally required audit records must never be deleted merely because an account is closed.
5. Delete/anonymize operations receive the inventory count, must be idempotent, and must report an affected count between zero and the inventory count.
6. Every adapter verifies its result. The finalizer is called only after every resource verifies successfully.
7. A safety/verification failure is sent to manual review. Timeouts and transient adapter errors use bounded retry. A lost lease is never retried by the stale worker.

## Required adapter coverage before enabling execution

The exact resource list must be reconciled against the complete database baseline migrations and deployed schema. At minimum, review and explicitly map:

- identity and authentication profile data;
- organization memberships, ownership transfer, and tenant-owned records;
- knowledge documents, embeddings, ingestion jobs, and private Storage objects;
- conversations, messages, and user memory;
- billing subscriptions, purchase bindings, usage records, invoices, and immutable ledger entries;
- audit/security events and fraud-prevention records;
- connected providers, exports, and processor-side copies;
- backups, retention windows, and deletion attestations.

Do not infer table names or foreign-key behavior from feature migrations alone. The repository currently lacks the initial schema migration chain, so the resource inventory is not yet complete.

## Identity finalization invariant

Identity removal is the final irreversible step. The finalizer must be idempotent and recoverable if the process stops between removing the identity and marking the request complete. It must preserve a non-PII recovery handle for the request until the terminal transition is durably recorded. Do not implement this with a best-effort sequence of unrelated HTTP calls without a reconciliation path.

## Deployment and secrets

- Run the worker as a separate trusted backend process, not in the mobile client or public API request path.
- Use a dedicated least-privilege service credential from the deployment secret manager. Never expose the Supabase service-role key to the app, logs, or repository.
- Keep the worker disabled until every required adapter, finalizer, retention policy, and recovery path has passed integration tests against a disposable database and isolated storage account.
- Do not run the new migrations against the canonical Supabase project until the full migration baseline, backup/PITR, and rollback/recovery plan are verified.

## Release gates

- [ ] Restore and verify the complete initial schema migration chain.
- [ ] Produce a table/foreign-key/storage inventory from the deployed schema.
- [ ] Approve the per-resource delete/anonymize/retain policy.
- [ ] Implement and test every required adapter, including organization-owner handling.
- [ ] Implement recoverable identity finalization and post-delete reconciliation.
- [ ] Test retries, stale leases, partial failure, duplicate delivery, and process restart.
- [ ] Verify deletion across primary DB, object storage, processors, logs, and backup expiry.
- [ ] Review jurisdiction-specific retention and account-deletion disclosures.
- [ ] Enable the worker only after explicit production release approval.
