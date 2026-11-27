# Knowledge runtime configuration

Knowledge runtime wiring is opt-in. Set DANG_KNOWLEDGE_ENABLED=true only after the local tokenizer file and embedding service have been provisioned.

Required settings:
- DANG_TOKENIZER_JSON: absolute path to a locally provisioned tokenizer.json compatible with the selected embedding model
- DANG_EMBEDDING_BASE_URL: HTTPS endpoint or loopback HTTP endpoint for a TEI-compatible embedding service
- SUPABASE_URL and SUPABASE_SECRET_KEY: server-side Supabase REST configuration

Optional settings:
- DANG_EMBEDDING_API_KEY
- DANG_EMBEDDING_BATCH_SIZE (default 16)
- DANG_CHUNK_TOKENS (default 700)
- DANG_CHUNK_OVERLAP_TOKENS (default 120)
- DANG_KNOWLEDGE_MAX_UPLOAD_BYTES (default 10 MiB)
- DANG_KNOWLEDGE_MAX_EXPANDED_BYTES (default 50 MiB)

The current Supabase vector column and retrieval RPC contract require exactly 1024 embedding dimensions. Keep DANG_EMBEDDING_DIMENSIONS unset or set it to 1024; the runtime rejects other values. Changing dimensions requires a coordinated schema migration, index rebuild and full re-embedding.

The tokenizer is loaded from disk and never downloaded at application startup. The configured tokenizer and embedding model must be the same model family/version. The API will fail startup when knowledge is explicitly enabled but required settings are missing or invalid; it will not silently fall back to a different model.
