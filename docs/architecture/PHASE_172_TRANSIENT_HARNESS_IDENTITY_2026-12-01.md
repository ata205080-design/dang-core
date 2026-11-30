# Phase 172 — Separate transient Harness identity from request identity

Date: 2026-12-01
Branch: `feature/backend-architecture-alignment`

## Finding

The foreground AgentCore created its in-memory Harness snapshot with
`run_id=context.request_id`. The current snapshot is not a persisted Durable Run,
but reusing the HTTP request identifier in the run-identity field blurred two
distinct contracts and risked teaching later integrations to treat a request ID
as a durable run ID.

## Change

- AgentCore now assigns a fresh UUID to the transient, in-memory Harness snapshot.
- The original `request_id`, organization ID, and actor ID remain separately bound
  to the snapshot.
- A regression test asserts that the transient Harness run ID differs from the
  request ID and that request, tenant, and actor identity remain unchanged.
- The change does not create or claim a database-backed durable run.

## Durable integration remains gated

A production Durable Run ID must still come from the canonical database
create-or-replay RPC, followed by lease acquisition and fencing. AgentCore remains
disconnected from `DurableRunCoordinator` until the authoritative seven historical
baseline migrations are recovered, the complete ordered migration chain passes
on disposable PostgreSQL 17, and Python/Ruff/SQL lifecycle suites pass.

Approval-specific resume remains blocked until the exact plan envelope, pending
step, approval ID, approved execution snapshot, fencing token, original
idempotency key, and audit linkage are persisted and verified atomically.
The generic resume path must not resume `waiting_for_approval`.

## Validation status

- GitHub read-back confirms the AgentCore source and regression test are present.
- The automatic Python Quality run for commit
  `2ec155455e9b71b002b711ddd381dcb891e9de83` failed before reporting any steps;
  its job has `steps: null`.
- The automatic Squid runtime workflow also failed before reporting any steps.
- No pytest, Ruff, PostgreSQL replay, or Squid runtime test pass is claimed.
- No manual workflow retry was initiated.

## Safety

No Supabase project or migration ledger was changed. No production migration,
deployment, provider activation, merge, or changes to PR #4 / PR #6 were made.
PR #7 remains Draft and targets
`feature/dang-core-google-audio-integration`.
