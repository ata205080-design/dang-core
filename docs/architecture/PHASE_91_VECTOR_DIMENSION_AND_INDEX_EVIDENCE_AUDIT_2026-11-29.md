# Phase 91 — Vector Dimension and Index Evidence Audit

Date: 2026-11-29

## Scope and change boundary

Read-only review of the existing DANG embedding, pgvector persistence, and dense retrieval contracts. Preserve the existing Supabase/RAG/vector architecture. No database, extension, index, provider, secret, or deployment changes are authorized or performed.

## Findings confirmed in source

- DANG already uses Supabase pgvector as its intended dense-vector store; there is no evidence that a separate vector database is needed.
- The Google embedding adapter defaults to `gemini-embedding-2` and requests `output_dimensionality=1024`. It rejects vectors with a different length or non-finite values.
- The knowledge runtime pins `DANG_EMBEDDING_DIMENSIONS` to exactly 1024 and rejects a different configured value.
- Hybrid retrieval independently expects 1024 dimensions before calling the repository.
- The original knowledge persistence/retrieval migration declares the dense search argument as `extensions.vector(1024)` and ranks with cosine distance (`<=>`).
- The later RPC-contract migration uses the unconstrained `extensions.vector` argument type but compares stored/query dimensions with `vector_dims`; the original typed RPC migration and current runtime still establish 1024 as the application contract.
- The isolated knowledge ingestion SQL bootstrap defines `knowledge_chunks.embedding` as `extensions.vector(1024)`.
- The disposable SQL bootstrap contains an HNSW cosine index, but it uses `vector(4)` as a small test fixture. The generated candidate schema contains a 1024-dimensional HNSW cosine index, but that file is explicitly a disposable candidate and is not authoritative migration history.

## What remains unproven

- The canonical baseline migration that owns the real `knowledge_chunks` table definition is among the seven missing source migrations. Therefore the exact production column typmod and canonical pgvector extension installation cannot be certified from authoritative migration history.
- The available HNSW index definitions are in test/disposable artifacts. They do not prove that the intended live Supabase project has an HNSW index, that it uses the correct cosine operator class, or that PostgreSQL selects it for the dense RPC.
- No live `pg_extension`, `pg_attribute`, `pg_indexes`, `pg_opclass`, or `EXPLAIN (ANALYZE, BUFFERS)` check was run. No production query plan or latency claim is made.
- The generated candidate is not a substitute for the missing baseline and must not be applied or treated as deployed schema evidence.

## Regression contract added

- Added static source assertions that keep the 1024-dimension contract aligned across the Google adapter, runtime factory, hybrid retrieval, SQL RPC, and isolated bootstrap.
- Added an explicit assertion that HNSW references found in the repository are fixture/candidate evidence only, not proof of production deployment.
- These are source-level assertions. They have not been executed in this session.

## Required verification after exact baseline recovery

1. Recover the seven canonical baseline migrations from a trusted source; do not reconstruct them from the live schema or generated candidate.
2. On the intended Supabase project, verify the `vector` extension and its `extensions` schema.
3. Verify `public.knowledge_chunks.embedding` is exactly `extensions.vector(1024)`.
4. Verify a partial HNSW index on `embedding` uses `extensions.vector_cosine_ops` and matches the query predicate.
5. Run `EXPLAIN (ANALYZE, BUFFERS)` for the actual dense search RPC with representative tenant/document filters; confirm whether the index is selected and measure latency.
6. Only if evidence shows the index is missing or ineffective, prepare a forward-only migration for review. Do not edit historical migrations or apply it without explicit approval.

## Verification and preservation

- All source reads and writes were limited to branch `integration/dang-backend-safe-consolidation-2026-11-29`.
- The regression-test file was fetched again after the update to verify the committed content.
- No test runner was executed; the preceding CI attempt had no available job steps, so it is not evidence of pass or fail of the test suite.
- No Supabase or Neon database, Storage, n8n workflow, Cloudflare configuration, payment/billing setting, secret, production deployment, pull request merge, or default branch was changed.

Phase 91 is a source audit with regression-test assertions authored; it is not runtime-verified or frozen.
