# Knowledge runtime configuration

Knowledge runtime wiring is opt-in. Set DANG_KNOWLEDGE_ENABLED=true only after the local tokenizer file and embedding service have been provisioned.

Required settings:
- DANG_TOKENIZER_JSON: absolute path to a locally provisioned tokenizer.json compatible with the selected embedding model
- DANG_EMBEDDING_BASE_URL: HTTPS endpoint, loopback HTTP endpoint, or explicitly trusted private-network HTTP endpoint for a TEI-compatible embedding service
- DANG_EMBEDDING_DIMENSIONS: fixed at 1024 for the current Supabase vector/RPC schema
- SUPABASE_URL and SUPABASE_SECRET_KEY: server-side Supabase REST configuration

Optional settings:
- DANG_EMBEDDING_API_KEY
- DANG_EMBEDDING_BATCH_SIZE (default 16)
- DANG_CHUNK_TOKENS (default 700)
- DANG_CHUNK_OVERLAP_TOKENS (default 120)
- DANG_KNOWLEDGE_MAX_UPLOAD_BYTES (default 10 MiB)
- DANG_KNOWLEDGE_MAX_EXPANDED_BYTES (default 50 MiB)
- DANG_OCR_ENGINE (default `ocrmypdf`; alternatively `tesseract`)
- DANG_OCR_LANGUAGES (default `eng+fas+ara`; language packs must be installed)
- DANG_OCR_TIMEOUT_SECONDS (default 180 seconds)
- DANG_OCR_MAX_PAGES (default 50)
- DANG_OCR_MAX_IMAGE_PIXELS (default 20,000,000; accepted range 1,000,000–80,000,000)

The current Supabase vector column and retrieval RPC contract require exactly 1024 embedding dimensions. Keep DANG_EMBEDDING_DIMENSIONS unset or set it to 1024; the runtime rejects other values. Changing dimensions requires a coordinated schema migration, index rebuild and full re-embedding.

JPEG/JPG and PNG OCR uses the local Tesseract executable in either PDF OCR mode. Image decoding is bounded by `DANG_OCR_MAX_IMAGE_PIXELS`; Tesseract image processing is capped at 60 seconds and 2 MiB of recognized text per image. These limits do not increase the 10 MiB default upload limit.

The tokenizer is loaded from disk and never downloaded at application startup. The configured tokenizer and embedding model must be the same model family/version. The API will fail startup when knowledge is explicitly enabled but required settings are missing or invalid; it will not silently fall back to a different model.


## Private service transport and reranking

`DANG_EMBEDDING_ALLOW_INSECURE_HTTP` defaults to `false`. Set it to `true` only when the embedding endpoint is an un-published service on a trusted private network (the supplied Compose file does this for the internal `embeddings` service). Do not use this flag for public or untrusted HTTP endpoints.

`DANG_RERANKER_BASE_URL` optionally enables the TEI `/rerank` cross-encoder adapter. `DANG_RERANKER_BATCH_SIZE` defaults to 16 (maximum 32) (the candidate ceiling is fixed at 200). `DANG_RERANKER_API_KEY` is optional; `DANG_RERANKER_ALLOW_INSECURE_HTTP` defaults to `false` and must only be enabled for an internal, un-published reranker service. If the reranker fails or returns invalid data, the search keeps validated RRF results and adds `reranker` to `degraded_sources`.

The runtime exposes the source document and chunk identifiers used in the model context. Reranking can change order and relevance scores but cannot inject chunks that were not in the original tenant-scoped retrieval set.


## Durable ingestion worker lifecycle

Document uploads are written to the Supabase-backed ingestion queue. The queue is the durable source of truth; an in-process scheduler is only a poll trigger.

The FastAPI application can run the configured `KnowledgeIngestionWorker` through an opt-in APScheduler job:

- `DANG_KNOWLEDGE_WORKER_ENABLED=false` by default
- `DANG_KNOWLEDGE_WORKER_INTERVAL_SECONDS=5` (1–300)
- `DANG_KNOWLEDGE_WORKER_BATCH_SIZE=10` (1–50; the worker also caps work by its configured concurrency)
- `DANG_KNOWLEDGE_WORKER_LEASE_SECONDS` and `DANG_KNOWLEDGE_WORKER_HEARTBEAT_SECONDS` control the fenced job lease

When the scheduler is disabled, uploads can be queued but are not processed by this FastAPI process; operate a separate worker process or explicitly enable the in-process scheduler after validating Supabase storage, ClamAV, tokenizer, OCR binaries/language packs, and the embedding endpoint. The scheduler starts and stops with the FastAPI lifespan and does not replace database-backed claims, leases, heartbeats, or retries.
