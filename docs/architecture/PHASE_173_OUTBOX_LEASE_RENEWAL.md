# Phase 173 — Fenced Outbox Lease Renewal

Date: 2026-12-01

## Problem

The operation worker renewed the relational operation lease while a handler was executing, but did not renew the corresponding transactional outbox delivery lease. A handler that ran longer than the original outbox lease could therefore leave its delivery claim eligible for reclamation even while the operation lease remained valid.

## Change

- Added `public.renew_agent_outbox_lease(uuid, uuid, integer)` as a SECURITY DEFINER RPC with an empty search path.
- The RPC only extends an unexpired `processing` row when the caller supplies the current outbox lease token.
- Direct execution is revoked from PUBLIC, anon, and authenticated; execution is granted only to service_role.
- The worker now claims the outbox event using the configured operation lease duration and renews the operation lease and outbox lease in the same heartbeat cycle.
- A lost outbox lease is treated as an unknown operation outcome; the worker does not blindly redeliver a potentially completed external side effect.
- Added Python adapter/worker tests and SQL coverage for expiry extension, refusal to resurrect an expired lease, fresh fencing after reclaim, stale-token rejection, and role grants.
- The migration is timestamped `20261129120000`, after operation ledger and operation status API migrations. Both PostgreSQL workflows apply the migrations in that order. Python Quality now applies the operation status API before running the SQL contract that exercises it.

## Validation

Source changes were read back from the active GitHub branch. GitHub Actions has repeatedly recorded the affected jobs as failed with `steps: null`; no test, lint, or SQL replay result is therefore claimed. No manual rerun was initiated.

## Safety

The migration is source-only. It was not applied to the canonical Supabase project. No production data, schema, deployment, external integration, or AgentCore wiring was changed. PR #7 remains Draft and unmerged.
