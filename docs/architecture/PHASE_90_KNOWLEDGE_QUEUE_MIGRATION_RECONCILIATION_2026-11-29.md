# Phase 90 — Knowledge Queue Migration Reconciliation

Date: 2026-11-29

## Scope and change boundary

Source-only reconciliation on the safe integration branch. The goal is to make the existing queue and worker migrations describe one coherent schema and to exercise their chronological replay in the isolated PostgreSQL CI harness. No production database, Storage, RAG provider, or workflow was changed.

## Reconciled queue schema

The original queue migration `20261126266000_dang_knowledge_ingestion_queue.sql` defines:
- `max_attempts` as a bounded per-job retry limit;
- `claimed_by` as the worker owner column;
- a global unique constraint on `document_id`.

The later additive migration had drifted to a `worker_id` column, omitted `max_attempts`, and used a second queue RPC implementation with hard-coded retry limits. This was inconsistent with the original queue and worker-completion migrations.

The later migration now:
- creates the same `max_attempts` and `claimed_by` contract when the queue table does not yet exist;
- removes the old global `knowledge_ingestion_jobs_document_id_key` constraint, because the later enqueue function intentionally uses the partial unique index for active jobs only;
- retains the partial unique index for one queued/processing job per document, allowing a new job after a terminal failed/completed job;
- uses the original bounded-attempt and wall-clock lease-fencing claim/failure RPC implementations;
- uses the worker-completion heartbeat and chunk replacement implementations, including service-role enforcement, active lease-token validation, vector dimension validation, and atomic chunk/document/job completion.

This is a forward additive correction in the later migration source. The earlier timestamped migration files were not rewritten.

## Regression tests and CI changes

- Added `tests/test_knowledge_ingestion_migration_contract.py` to check the table lineage, active-only uniqueness, bounded attempts, lease fencing, worker role checks, vector dimensions, and migration/test ordering.
- Extended `supabase/tests/knowledge_ingestion_queue.sql` to cover expired lease reclaim with a new token, rejection of the old token, and idempotent re-enqueue after terminal failure.
- Extended the isolated SQL bootstrap with `auth.users` and an `auth.role()` test helper.
- Updated the PostgreSQL CI step to replay the queue migration, worker completion migration, and later completion migration in timestamp order, then run both knowledge completion and queue SQL tests.
- Added the new migration contract test to the Ruff changed-file scope.

## Important limits

- These changes have only been written and fetched back from GitHub. Python tests, Ruff, PostgreSQL migration replay, and SQL integration tests have not been executed in this session.
- The CI workflow has previously failed to allocate a runner (`runner_id=0`, no steps); no successful run is available yet. A CI configuration change is not evidence that the chain now passes.
- The seven canonical tenant/RAG baseline migration sources remain unrecovered. The strict canonical baseline gate therefore remains a blocker for production release.
- The pgvector production extension, embedding column, dimensions, and HNSW index are still not proven against the live Supabase project. This phase does not create or apply a vector index.
- No Supabase/Neon schema or data, Storage policy, n8n workflow, Cloudflare configuration, payment/billing setting, secret, production deployment, pull request merge, or default branch was changed.

Phase 90 is source-reconciled but not runtime-verified or frozen.
