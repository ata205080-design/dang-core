# Phase 19 — RAG Migration Compatibility and Active Scope Audit
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope and method
Read-only source comparison of the integration branch's existing RAG migrations and runtime wiring against the newer knowledge-ingestion completion migration and related PR #1 changes. No tests were run, no SQL was applied, and no production or runtime code was modified.

## Finding 1 — The active FastAPI application currently registers the audio router
The integration branch's current `apps/api/src/dang/app.py` imports `audio_router` and unconditionally calls `application.include_router(audio_router)`. `DANG_AUDIO_ENABLED` only gates construction of the audio runtime; it does not gate router registration. The application also stores `audio_runtime` in state and closes it in lifespan.

This is an active source-level scope mismatch with the approved text-only DANG product. The router may return unavailable responses when no runtime is configured, but its API routes remain registered. Do not remove the legacy audio implementation files or legacy n8n workflows blindly. A separately reviewed, minimal correction should exclude only the router from the active application route table and remove runtime wiring only after caller/dependency review. No such code change was made here.

## Finding 2 — The newer knowledge-ingestion migration conflicts with the existing RAG schema/RPC contracts
The integration branch contains `20261128125959_dang_knowledge_ingestion_completion.sql`. It must not be applied to canonical Supabase or treated as a safe additive migration without repair.

### 2.1 Incompatible RPC return type
Existing migration `20261126260000_dang_knowledge_persistence_and_retrieval.sql` defines:
`public.replace_knowledge_document_chunks(uuid, uuid, jsonb) RETURNS integer`.
The later migration uses `CREATE OR REPLACE FUNCTION` for the same argument signature but declares `RETURNS boolean`. PostgreSQL does not permit `CREATE OR REPLACE FUNCTION` to change a function's return type. This is a deterministic migration incompatibility unless a separately reviewed DROP/recreate or new versioned RPC is used, with callers/grants updated safely.

### 2.2 Queue table shape is not additive-compatible
Existing migration `20261126266000_dang_knowledge_ingestion_queue.sql` creates `knowledge_ingestion_jobs` with a global unique constraint on `document_id`, `max_attempts`, `claimed_by`, and lease/status constraints.
The later migration uses `CREATE TABLE IF NOT EXISTS` with a different shape: it declares `worker_id`, omits `max_attempts`, and adds a partial unique index. Because the table already exists, `CREATE TABLE IF NOT EXISTS` will not add/rename/reconcile those columns or constraints. Later functions in the newer migration reference `worker_id`, which is absent from the existing table. The worker claim/failure paths therefore are not compatible with the existing table as written.

The new enqueue function also targets the partial unique index for active jobs while the existing table has a global unique constraint on document_id. Terminal rows can still conflict with the global constraint, so the new conflict target does not safely preserve the existing retry/reset behavior for completed/failed jobs. Preserve the existing queue schema and adapt functions to its actual contract, or design a separately versioned migration after a disposable-database compatibility test.

### 2.3 Existing document creation invariants are weakened
The earlier RPC contract validates that `p_source_uri` exactly identifies the organization's and document's private-storage object path, and bounds metadata size. The newer replacement checks only that the URI is non-empty and below a length ceiling; it does not retain the exact tenant/document storage-path validation or the prior metadata byte-size limit. This weakens a storage/tenant integrity boundary and must not be accepted as a harmless refactor.

### 2.4 Existing queue worker lifecycle is already implemented
The integration branch already has queue, claim, heartbeat, worker completion, lease fencing, retry and status migrations/tests. The newer migration duplicates/replaces parts of that system rather than clearly extending the existing contract. The correct path is reconcile against the current schema and worker code; do not introduce a second queue or replace the existing one.

## Finding 3 — RAG runtime configuration and reranker contract drift
Existing runtime documentation describes a TEI-compatible embedding endpoint via `DANG_EMBEDDING_BASE_URL` and optional TEI reranker via `DANG_RERANKER_BASE_URL`. PR #1's runtime factory replaces the embedding provider with Google Gemini Embedding 2 and unconditionally passes `reranker=None`, removing the existing configured TEI reranker from runtime use. This may be a valid future Google-first decision, but it is not a drop-in compatible change and no provider migration, tokenizer compatibility benchmark, index re-embedding, or retrieval quality comparison is evidenced here. Confirm the canonical provider strategy and retain the existing reranker behavior unless an approved replacement is verified.

## Finding 4 — LLM provider policy change needs an explicit compatibility decision
PR #1's runtime factory removes OpenAI-compatible and Ollama provider construction and enforces Google Gemini cloud-only operation. This conflicts with older provider configuration paths and any local-only deployment expectations. Google-first may be the desired product direction, but the removal of provider alternatives and local-only mode must be an explicit architecture decision, not an incidental side effect of a RAG update. No change was made.

## Required safe sequence
1. Keep the existing canonical Supabase project untouched; do not apply `20261128125959` as written.
2. Reconcile the new queue functions against the existing table, worker and RPC signatures in a disposable PostgreSQL environment.
3. Preserve exact tenant storage-path validation and metadata bounds.
4. Decide and document the canonical embedding provider and reranker strategy; verify tokenizer/model compatibility and retrieval quality before switching.
5. Keep DANG's active API text-only through a separately reviewed route-surface correction; preserve legacy audio files pending dependency inventory.
6. Restore CI runner availability and run existing Python/Ruff/disposable PostgreSQL gates before any code or schema acceptance.

## Evidence limits
Findings are source-level comparisons of repository migration files and application wiring. No PostgreSQL migration execution, runtime endpoint test, CI test, or production mutation was performed. No test is claimed as passing.


### 2.5 The new SQL test harness does not exercise the real upgrade path
PR #1's `supabase/tests/knowledge_ingestion_bootstrap.sql` creates a simplified `knowledge_documents` and `knowledge_chunks` schema, but does not first create the already-existing `knowledge_ingestion_jobs` table with its actual `max_attempts`, `claimed_by`, global unique constraint and lease checks. The PR workflow then applies the new completion migration to this clean/simplified harness and separately to the generated baseline candidate; it does not apply the full existing RAG migration chain before applying the new migration. Consequently, the harness creates the new queue table shape from scratch and cannot expose the table-shape upgrade conflict described in Finding 2.2. The SQL test checks that objects and grants exist after the migration, but not compatibility with the deployed predecessor schema. A required future test must apply the complete existing RAG migration sequence first, then apply the candidate migration, then exercise enqueue/retry/claim/heartbeat/fenced completion/status and tenant isolation.

### 2.6 Existing source-URI validation is not covered by the new SQL test
The completion SQL test checks presence of RPCs and privileges, but it does not exercise rejection of a storage URI that points to another tenant or another document. The prior RPC's exact organization/document object-path check therefore has no regression test in this new suite.


## Live canonical Supabase verification (read-only)
Canonical project `xxcofgrqofonjqrckkze` was inspected without applying SQL or changing settings.

- The migration ledger currently contains exactly the seven baseline migrations listed in `docs/database/baseline-migrations.json`; none of the later source migrations dated 2026-11-26 through 2026-11-28 appears in the live ledger.
- Live `public.knowledge_documents` and `public.knowledge_chunks` tables exist. The chunk embedding column is `vector(1024)`.
- Live `public.knowledge_ingestion_jobs` is absent (no columns returned for that table).
- The only live public knowledge-related RPC returned by catalog inspection is `public.search_knowledge_chunks(uuid, vector, integer, uuid)`; the later enqueue/claim/heartbeat/worker completion and status RPCs are not live.
- Live policies exist for tenant-scoped select and manager-role write operations on documents/chunks.

This means the existing RAG document/chunk foundation is live, while the repository's subsequent durable-ingestion queue and worker lifecycle migrations remain source-only and unapplied. The compatibility findings above describe the intended repository migration chain (apply the existing queue migration, then the newer completion migration); they must not be misread as evidence that the queue table currently exists in canonical Supabase. The correct production state is not to apply either set of pending migrations until the full chain is reconciled, tested on a disposable database, and explicitly approved. No canonical database mutation was performed.


## Additional PR #1 release-surface conflict — Cloudflare replay guard regression
A byte-level source comparison of PR #1's `deploy/cloudflare/test-gateway/worker.js` with the current integration branch found a security-significant regression if PR #1's Worker file is merged wholesale:

- PR #1's Durable Object stores only `jti` as the primary key; the integration branch stores a unique `idempotency_key` and unique `jti`.
- PR #1 accepts replay consumption without validating or storing an idempotency key. The integration branch requires a bounded idempotency key and binds it to the JTI.
- PR #1 names the Durable Object by JTI alone. The integration branch scopes replay storage by tenant and user, so a replay key cannot be detached from the authenticated identity scope.
- PR #1's `alarm()` deletes every replay row, including unexpired proofs. The integration branch deletes only expired rows and schedules the next cleanup alarm.
- PR #1's worker posts to a hard-coded test webhook URL. The integration branch uses a configured URL with strict HTTPS, host and path allowlisting plus a bounded timeout.

The Worker file is therefore not safe to take from PR #1 as a replacement. Preserve the integration branch's newer replay guard and webhook target validation. PR #1's Worker should be treated as stale and excluded from any selective integration unless an explicit three-way reconciliation and test is completed.

## Additional configuration compatibility note
PR #1's `.env.example` removes the local embedding-server and TEI reranker configuration, changes OCR languages from `eng+fas+ara` to `eng`, and presents Google-only cloud embedding configuration. This changes supported deployment modes and language coverage. It is not safe to replace the current environment template until the approved Google-only/cloud-vs-local decision, required OCR language packs, and reranker replacement are confirmed. Existing deployments should not be asked to silently switch to English-only OCR.


### Cloudflare-to-n8n envelope contract mismatch
The PR #1 Worker emits the HMAC proof under `proof` and its verifier reads `body.proof`. The current integration branch's Worker and the PR #3-aligned n8n central workflow use `gatewayProof`. The PR #1 Worker therefore does not match the currently reviewed gateway envelope contract; even a correctly signed request may be rejected by the downstream n8n validator. This is an additional reason not to restore PR #1's Worker entrypoint.
