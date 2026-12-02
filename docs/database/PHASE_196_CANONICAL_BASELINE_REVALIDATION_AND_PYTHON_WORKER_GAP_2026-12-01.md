# Phase 196 — Canonical Baseline Revalidation and Python Worker Runtime Gap

Date: 2026-12-01
Repository: `ata205080-design/dang-core`
Audited PR: #7
Audited branch: `feature/backend-architecture-alignment`
Audited head: `5c6bdaeb6b1d275d0bb6dc879006ac738216a47e`
Scope: read-only GitHub source and PR verification. No application, SQL, database, deployment, or runtime changes.

## Executive result

The seven authoritative historical Supabase baseline SQL files remain unrecovered. This was rechecked directly against the exact PR head, not inferred only from earlier reports.

The current head's three PR-triggered workflows all completed successfully:
- Python Quality #3896 — success.
- Durable Run PostgreSQL Contract #241 — success.
- Squid Egress Proxy Runtime #1356 — success.

These are CI results on disposable GitHub-hosted environments. They do not prove the missing historical baseline sources have been restored, do not authorize production migrations, and do not establish end-to-end AgentCore approval resume.

## Canonical baseline source revalidation

The following exact paths were requested from GitHub at the audited head. All seven returned HTTP 404 / NOT_FOUND:

1. `supabase/migrations/20261116100312_dang_initial_private_schema.sql`
2. `supabase/migrations/20261116100324_dang_security_and_fk_index_hardening.sql`
3. `supabase/migrations/20261116185828_dang_auto_create_profile_on_signup.sql`
4. `supabase/migrations/20261126150525_dang_multitenant_core_v1.sql`
5. `supabase/migrations/20261126150631_dang_rls_hardening_and_fk_delete_scope.sql`
6. `supabase/migrations/20261126150925_dang_rls_tenant_scoping_and_rag_v1.sql`
7. `supabase/migrations/20261126151030_dang_rls_policy_performance_and_fk_indexes.sql`

The complete PR #7 changed-file inventory contains 228 paths. None is one of these seven historical migration files. It contains the later operation-ledger/outbox and Durable Run feature migrations, but those are not substitutes for the missing baseline history.

Repository code search also returned no exact matches for the seven filenames. The search endpoint covers the repository default branch; the direct file lookups above independently establish absence at the audited PR head.

## PR and CI state

PR #7 metadata was re-read:
- State: open.
- Draft: true.
- Merged: false.
- Base: `feature/dang-core-google-audio-integration`.
- Head: `feature/backend-architecture-alignment`.
- Head SHA: `5c6bdaeb6b1d275d0bb6dc879006ac738216a47e`.

No PR metadata or branch state was changed.

## Python-native worker readiness finding

The current Celery source was read at the audited head:
- `apps/api/src/dang/workers/celery.py` is a guarded CLI entrypoint.
- `apps/api/src/dang/workers/celery_app.py` creates a Redis-backed Celery app with JSON-only serialization, ignored Celery result backend, late acknowledgements, worker-loss rejection, prefetch 1, and remote Redis TLS enforcement.
- The factory does not register/import concrete task functions, configure task routes, or enable task autodiscovery.
- The current `render.yaml` declares only the API web service. It has no separate Celery worker service or worker start command.
- A PostgreSQL-backed `OperationOutboxWorker` already exists as a distinct Python worker path. The current manifest keeps operation worker/scheduler flags disabled.

Therefore Celery remains bootstrap/configuration only. Do not start or enable it, add a live worker process, or dual-submit work to Celery and the existing outbox path until the task ownership, durable handoff, tenant reload, fencing, idempotency, retry/recovery, and Redis integration tests are implemented and reviewed. This is a separate implementation gap; it does not justify introducing any low-code automation platform.

## Required next actions

1. Recover the seven original SQL files from the original developer workspace, its local Git object database, editor history, or a verified backup.
2. Preserve original bytes and filenames; record SHA-256 and provenance for every recovered file.
3. Reconcile the recovered files against the canonical migration ledger and live schema catalog.
4. Replay the complete ordered chain on disposable PostgreSQL 17 and pass all SQL, Python/Ruff, and concurrency/fencing gates.
5. Separately complete the approval-specific AgentCore durable suspension/resume path before connecting AgentCore to Durable Run.
6. Implement and test a single explicit Python worker execution topology before any Celery activation.

## Safety and exit status

- Historical baseline recovery: **BLOCKED / NOT RECOVERED**.
- CI on audited head: **3/3 successful**.
- Celery task execution: **NOT IMPLEMENTED / NOT VERIFIED**.
- Separate Render Celery worker: **ABSENT**.
- Approval-specific AgentCore Durable Resume: **INCOMPLETE**.
- Canonical Supabase project: unchanged.
- No migration, DDL, DML, grant, policy, or production setting was changed.
- No deployment, merge, or live worker activation occurred.
- PR #7 remains open, Draft, and unmerged.
