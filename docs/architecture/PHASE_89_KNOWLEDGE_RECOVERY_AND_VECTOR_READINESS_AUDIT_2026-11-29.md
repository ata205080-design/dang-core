# Phase 89 — Knowledge Recovery and Vector Readiness Audit

Date: 2026-11-29

## Scope

Audit the existing knowledge ingestion recovery path and vector retrieval contracts. Preserve existing Supabase, RAG, Storage, worker, embedding, and production infrastructure. No schema or live infrastructure changes are authorized in this phase.

## Confirmed application behavior

- The worker heartbeats during both Storage download and ingestion. A failed heartbeat cancels the in-flight download/ingestion task and returns a deferred outcome; it does not attempt a second execution under a stale lease.
- The worker queue adapter records transport/timeouts as retryable and ordinary validation/extraction failures as terminal by default.
- The ingestion pipeline completes malware scan, extraction/OCR, language metadata, chunking, and all embedding calls and validates vector count, dimensions, and finite numeric values before invoking repository persistence.
- Worker persistence uses `replace_knowledge_document_chunks_from_worker(job_id, lease_token, chunks)`. The SQL contract locks the active job row and document row, checks the current lease token and expiry, replaces the complete chunk set, marks the document ready, and completes the job in one transaction. A stale token is rejected.
- The queue SQL contains bounded retry attempts and reclaims an expired processing lease with a new lease token while attempts remain. Existing SQL tests cover explicit retryable failure and a fresh lease on retry; this phase extends the SQL test source to cover expiry-driven reclaim and rejection of the old heartbeat token.

## Regression coverage added

1. `tests/test_knowledge_ingestion.py`
   - Embedding failure must not call chunk persistence.
   - Cancellation while extraction is running in a worker thread must not continue to embedding or persistence after the extraction thread eventually exits.
2. `tests/test_knowledge_worker.py`
   - A transient HTTPX read timeout is recorded as retryable, rather than as a terminal document failure.
3. `supabase/tests/knowledge_ingestion_queue.sql`
   - Expire an active lease, reclaim the same job with an incremented attempt and a new fencing token, and verify that the previous token cannot renew the lease.

These are authored regression tests; they have not been executed in this phase. The current CI SQL job bootstraps an isolated 1024-dimension knowledge schema and runs the later `20261128125959` migration, but it does not replay the earlier `20261126266000` queue migration and does not execute `supabase/tests/knowledge_ingestion_queue.sql`. Therefore the current CI SQL path does not detect the queue-table migration conflict or execute the new expiry-recovery SQL assertions.

## Blocking migration-contract conflict

The available migration sources contain two incompatible definitions of `public.knowledge_ingestion_jobs`:

- `20261126266000_dang_knowledge_ingestion_queue.sql` defines `claimed_by` and `max_attempts`.
- The later `20261128125959_dang_knowledge_ingestion_completion.sql` uses `CREATE TABLE IF NOT EXISTS` with `worker_id` and no `max_attempts`, then defines queue functions that read/write `worker_id`.
- Because the earlier migration has already created the table in a chronological migration replay, the later `CREATE TABLE IF NOT EXISTS` does not add `worker_id`. The two migrations therefore do not describe one consistent queue table contract. The worker completion migration from 2026-11-26 also uses `claimed_by`.

This is a source-level migration-chain blocker. Do not apply or repair these migrations against production until the authoritative baseline and intended queue schema are recovered and the complete migration chain is reconciled. No live database was queried or changed in this phase.

## Vector / pgvector readiness

- The retrieval RPC source accepts `extensions.vector(1024)` and orders by cosine distance using `<=>`.
- Chunk persistence casts embedding JSON to `extensions.vector` and validates dimensions against the `knowledge_chunks.embedding` column where that contract is present.
- The isolated knowledge SQL bootstrap creates the `vector` extension in schema `extensions` and a test `vector(1024)` column, but no HNSW index. A separate disposable schema bootstrap creates a `vector(4)` column and an HNSW cosine index. Both are test fixtures and neither proves production deployment.
- The available production migration files inspected in this phase do not establish the canonical pgvector extension installation, production embedding column definition, or production HNSW index. Those definitions may belong to the missing baseline migrations, which are still unrecovered. The retrieval RPC source alone does not prove that the live project has a working vector index.

Do not create a second vector database or apply an improvised index migration. First recover the exact baseline, then verify on the intended Supabase project: extension/schema, column type and dimensions, cosine operator class/index, embedding provider dimensions, and the actual query plan for the dense search RPC.

## Verification and change boundary

- GitHub files were read from the safe integration branch only.
- Test source and this audit document are not runtime-verified. Pytest, Ruff, PostgreSQL migration replay, SQL integration tests, and live vector query-plan checks have not run.
- No Supabase or Neon schema/data was changed.
- No Storage policy, RAG runtime, n8n workflow, Cloudflare configuration, payment/billing setting, secret, production deployment, pull request merge, or default branch was changed.

Phase 89 is an audit and regression-test-source phase, not verified or frozen.
