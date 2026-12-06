# Google multilingual knowledge ingestion

DANG's active RAG, planning, and response paths use Google Gemini only; OpenAI-compatible and Ollama adapters are not registered by the production runtime factory.

- Agent planning and final responses: `DANG_LLM_GEMINI_MODEL` (defaults to `gemini-3.1-flash-lite`)
- Language metadata: `gemini-3.1-flash-lite`
- Text embeddings: `gemini-embedding-2`
- Query embeddings use Google's documented `task: search result | query: ...` instruction.
- Document embeddings use Google's `title: ... | text: ...` instruction.

The current Supabase column is `vector(1024)`. Gemini Embedding 2 supports multimodal text, image, video, audio, and document embeddings across 100+ languages. Google recommends 768, 1536, or 3072 output dimensions; DANG retains 1024 to match the deployed schema and avoid an unapproved vector-column migration and complete re-embedding. See the [official Gemini Embeddings guide](https://ai.google.dev/gemini-api/docs/embeddings).

## Language handling

Agent requests default to `language=auto`; the planner and responder infer the language from the current user request. The model router uses an open-vocabulary language capability rather than a configured language allowlist.

Document language detection is open-vocabulary. The model returns BCP-47 tags and writing-system metadata without a hard-coded list of supported languages. Low-confidence results are stored as `und` with an `uncertain` status. Mixed-language documents may carry multiple tags.

Detection is metadata-only. It does not translate, summarize, transliterate, or rewrite the source. Long documents are sampled at the beginning, middle, and end for document-level language metadata; the `language_sampled` flag records this limitation. Chunk boundaries use tokenizer offsets and preserve combining marks, variation selectors, emoji modifiers, joiner sequences, and common Unicode sentence/paragraph boundaries.

Text extraction from scanned PDFs still depends on the OCR engine and language packs installed on the server. JPG/JPEG/PNG images use the bounded local Tesseract image OCR adapter, with the same installed language packs configured through `DANG_OCR_LANGUAGES`. This setting is an OCR-engine configuration, not a product language allowlist. Runtime startup now executes `tesseract --list-langs` with a 10-second timeout and fails closed if Tesseract is unavailable or any configured language pack is missing. This verifies installation, not OCR recognition quality for every script/font. Dynamic Gemini language detection begins after OCR has produced text; it cannot recover text that the configured OCR engine failed to recognize. Google Gemini supports native PDF document input, but that direct-document OCR/extraction fallback is not yet wired into this ingestion pipeline.

## Configuration

Set these server-side environment variables:

- `GEMINI_API_KEY`
- `DANG_GEMINI_LANGUAGE_MODEL=gemini-3.1-flash-lite`
- `DANG_GEMINI_EMBEDDING_MODEL=gemini-embedding-2`
- `DANG_EMBEDDING_DIMENSIONS=1024`
- `DANG_TOKENIZER_JSON` (local tokenizer JSON used only for chunk sizing/offsets; it is not an inference provider)
- `DANG_OCR_LANGUAGES` (Tesseract/OCRmyPDF language-pack codes actually installed on the server; startup verifies these with Tesseract `--list-langs`; this does not limit Gemini's language detection after text extraction)
- `DANG_KNOWLEDGE_MAX_UPLOAD_BYTES` (default 25 MiB; configurable up to 100 MiB) and `DANG_OCR_MAX_PAGES` (default 100; configurable up to 500). OCR pixel, expanded-size, and time limits remain enforced. `DANG_OCR_TIMEOUT_SECONDS` defaults to 300 seconds for PDF OCR.
- Optional `DANG_RERANKER_URL` and `DANG_RERANKER_API_KEY` to enable the TEI reranker; HTTPS is required except explicitly trusted internal HTTP or loopback. The reranker is disabled when the URL is empty.
- `DANG_CLAMAV_HOST` and the OCR settings required by the deployment
- `DANG_KNOWLEDGE_WORKER_WEBHOOK_KEY` (at least 32 random characters)

Never put `GEMINI_API_KEY` or the worker key in browser code, source control, or n8n workflow literals. Store the worker key as an n8n HTTP Header credential.

## Processing flow

1. An authenticated organization member uploads a file to `POST /v1/knowledge/documents`.
2. FastAPI verifies the user's Supabase access token, stores the file in the tenant-scoped knowledge bucket, and creates the pending document row with a SHA-256 content hash.
3. The tenant-scoped enqueue RPC creates or returns one active job for that document.
4. n8n may schedule `POST /internal/knowledge/run-batch?limit=10` with header `X-DANG-Knowledge-Worker-Key`. The endpoint is disabled until the worker runtime and strong key are configured.
5. The trusted worker claims jobs with `FOR UPDATE SKIP LOCKED`, uses expiring lease tokens and heartbeats, and reclaims expired leases. Old workers cannot commit after their lease token is replaced.
6. ClamAV scans the file, the extractor/OCR produces text, Gemini detects language, Unicode-aware chunking runs, and Gemini Embedding 2 generates vectors.
7. A single database RPC replaces all chunks and marks the document ready in one transaction. Any failure leaves the document non-ready and the queue records a retryable or terminal error.
8. When `DANG_RERANKER_URL` is configured, the TEI reranker reorders the fused tenant-scoped candidates; an unavailable reranker degrades gracefully to the hybrid ranking.

User-facing retrieval calls use the user's Supabase JWT. Worker-only RPCs are executable only by `service_role`; raw lease records are not readable by `authenticated` users.

## Migration and verification

The additive migration is:

`supabase/migrations/20261128125959_dang_knowledge_ingestion_completion.sql`
`supabase/migrations/20261128134000_dang_revoke_client_truncate_privileges.sql`

The second migration removes `TRUNCATE` from client roles because PostgreSQL `TRUNCATE` bypasses RLS. The live project currently grants this privilege to `anon` on four legacy tables and to `authenticated` on all 14 public tables. The current RLS policies are scoped to `authenticated`; no `anon` policies were found, but that does not make `TRUNCATE` safe.

They must be reviewed and applied in a non-production test project first. It is not applied by this code change. The repository branch still needs the seven baseline migration source files that correspond to the existing deployed migration history before a clean-room database bootstrap can be considered reproducible.

Run the Python tests with:

```bash
pytest -q
```

Run the SQL contract checks after applying the migration in an isolated Supabase test project:

```bash
supabase test db
```

Do not activate the n8n worker schedule or deploy the migration until the API is deployed with its Google and worker secrets, the SQL contract checks pass, and tenant-isolation/lease-recovery integration tests pass.
