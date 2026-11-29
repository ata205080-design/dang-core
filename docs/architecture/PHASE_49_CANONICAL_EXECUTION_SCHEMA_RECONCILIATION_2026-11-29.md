# Phase 49 — Canonical Execution Schema Reconciliation

## Status: BLOCKED — source-only, no production changes

### Live canonical evidence

Read-only inspection of Supabase project `xxcofgrqofonjqrckkze` on 2026-11-29 returned:

- The migration ledger contains exactly the seven baseline versions recorded in `docs/database/baseline-migrations.json`.
- `information_schema.tables` returned no matching objects for:
  - `public.execution_idempotency`
  - `public.agent_run_steps`
  - `public.agent_run_leases`
  - `public.approval_requests`
  - `public.approval_execution_payloads`
- `pg_proc` returned no matching functions for:
  - `reserve_execution_idempotency`
  - `renew_execution_idempotency_lease`
  - `mark_execution_idempotency_accepted`
  - `complete_execution_idempotency`
  - `claim_agent_run`
  - `record_agent_run_step`

The live project therefore does not currently contain the durable execution/idempotency schema assumed by Phases 45–48. The exact seven baseline SQL files remain absent from the inspected branch. Separately, the later source-only execution/approval migrations beginning with `20261126180000_dang_tool_execution_persistence.sql` are present on the integration branch, but they are not in the live migration ledger and must not be mistaken for applied schema.

### Required next steps

1. Recover the exact canonical SQL source files from the original authoring repository, CI artifacts, or a verified backup.
2. Compare recovered source checksums and migration order against the live migration ledger.
3. Identify the exact source migration that creates `execution_idempotency`, its constraints, status checks, and RPCs.
4. Reconcile Phases 45–48 against that canonical schema in an isolated disposable database.
5. Run migration tests, PostgreSQL concurrency tests, and dispatcher/persistence tests before any deployment proposal.

### Safety decision

- Do not apply Phases 45–48 to the canonical project.
- Do not synthesize missing baseline SQL from live schema introspection.
- Do not add a parallel idempotency table or duplicate RPC family.
- Do not enable n8n workflows or deploy runtime changes.
- Phase48 now has a fail-closed preflight that raises if the expected table, columns, or response-consistency constraint are missing. This is a guardrail, not proof that the migration is ready to apply.

### Verification limits

The SQL checks above were read-only. No schema, data, RLS policy, function, migration ledger, n8n workflow, Cloudflare Worker, secret, or deployment was changed. GitHub CI and local test execution have not been performed for this phase.
