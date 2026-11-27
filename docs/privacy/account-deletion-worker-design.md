# Account deletion worker — staged execution design

## Current scope

The account-deletion API records an authenticated user's request and exposes its status. The base table is `public.account_deletion_requests`. This worker foundation adds a service-role-only claim RPC with a five-minute lease, `FOR UPDATE SKIP LOCKED`, a random lease token, retry count, and delayed eligibility. It does **not** erase data, revoke identity, or mark a request completed.

## Claim contract

- Worker calls `public.claim_account_deletion_request()` using the service-role credential held only by the server worker.
- At most one concurrent worker receives a particular live lease.
- An abandoned `processing` request becomes eligible after its lease expires.
- Each claim increments `attempt_count`; after five claims it is no longer auto-claimed and requires operator review.
- The returned `lease_token` is a fencing token. Any future heartbeat, release, or completion RPC must require the current token and reject stale workers.
- The RPC returns no request when nothing is eligible.
- Never expose this RPC to `anon` or `authenticated`, and never put service-role credentials in the mobile app.

## Required worker stages before real deletion

1. **Preflight:** verify the requesting identity, account state, and that the user is not the sole owner of an active organization. If sole owner, require ownership transfer or organization closure through a separate authorized process; do not delete organization data implicitly.
2. **Inventory:** enumerate user-owned personal data, memberships, sessions, connected integrations, uploaded objects, embeddings, and processor copies. Distinguish user-owned records from tenant-owned business records.
3. **Retention classification:** preserve invoices, payment ledger entries, tax/accounting evidence, security audit records, and other legally required records under documented retention rules. Remove or pseudonymize personal identifiers only where lawful and safe.
4. **Revocation:** revoke sessions and credentials, disable integrations, and prevent new writes while the deletion job is executing.
5. **Erasure:** delete or irreversibly anonymize only inventoried personal data, using idempotent bounded batches. Never cascade-delete an organization, shared knowledge base, or financial history merely because one member requested deletion.
6. **External processors:** issue deletion requests to configured processors and record processor, request ID, outcome, and timestamp without retaining raw secrets.
7. **Verification:** query each inventory category after erasure; unresolved categories keep the request in a non-completed state.
8. **Completion:** a future completion RPC must verify the active lease token, successful verification, and required processor outcomes before setting `completed` and `processed_at`.

## Operational safeguards

- No raw access tokens, purchase tokens, passwords, or document contents in job logs.
- Store short error codes, not exception text or PII, in `last_error_code`.
- Use bounded retries with backoff; after five claims stop automatic retries and alert for manual review.
- Every destructive step must be idempotent and tenant-scoped.
- Use a dry-run inventory report before enabling destructive execution.
- Do not run this migration against the canonical production database without the normal reviewed migration and backup/PITR gate.

## Not yet implemented / release blockers

- Worker runtime and queue polling.
- Lease heartbeat, retry scheduling, stale-token fencing for every mutation, and safe terminal transition RPCs.
- Organization-owner transfer/closure workflow.
- Per-table and per-object storage deletion inventory.
- Processor deletion adapters and verification.
- End-to-end tests against a disposable database with multiple tenants and concurrent workers.
- Legal retention policy approval for each target jurisdiction.
