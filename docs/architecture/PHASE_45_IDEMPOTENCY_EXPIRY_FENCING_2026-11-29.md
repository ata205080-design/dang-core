# Phase 45 — Idempotency Lease Expiry Fencing

## Finding

The current `complete_execution_idempotency` RPC checks the organization, idempotency key, payload fingerprint, fencing token, and reserved status. It does not check that the lease is still unexpired. Consequently, a worker may write a terminal response after its lease deadline if no other worker has yet reclaimed the reservation.

## Change

Added a forward-only source migration that replaces the existing RPC body and adds `lease_expires_at > now()` to the terminal update predicate. The current fencing token and all existing tenant/request/status predicates remain required. The migration does not widen function privileges; `CREATE OR REPLACE` preserves the existing service-role-only execute grant.

Added source-contract tests for expiry, fencing token, payload fingerprint, reserved status, and privilege non-expansion.

## Safety

- Migration is committed to the integration branch only; it has not been applied to Supabase.
- No production data, schema, RLS, n8n workflow, Cloudflare Worker, credentials, or deployment was changed.
- Tests are source-contract checks, not a live PostgreSQL concurrency test.
- The seven missing canonical baseline SQL sources remain a release gate.

## Remaining Agent Run lifecycle gate

The active `/v1/agent/run` route still does not create/load a durable run, persist an immutable plan, claim a run lease, or resume the exact approved snapshot. Existing `agent_runs` base-table DDL belongs to the missing canonical baseline source, so a complete safe route integration cannot yet be proven from repository sources alone. Recover and verify that exact source before enabling durable run orchestration.
