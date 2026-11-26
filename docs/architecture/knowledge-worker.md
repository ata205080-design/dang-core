# Knowledge ingestion worker

The document upload API stores the original file in the private \`dang-knowledge\` Storage bucket, creates a tenant-scoped \`knowledge_documents\` row, and enqueues an idempotent ingestion job. The upload endpoint returns HTTP 202 with \`document_id\`, \`job_id\`, and \`status=queued\`. It does not run OCR or embedding work in the API request.

## Start a dedicated worker

Run the worker as a separate process using the same API image and Python environment:

\`\`\`bash
python -m dang.knowledge.worker_main
\`\`\`

The worker is not started automatically by API startup. Deploy it as a separate process/service and scale it independently from the API.

## Required configuration

The worker uses the existing runtime configuration:

- \`SUPABASE_URL\`
- \`SUPABASE_SECRET_KEY\` — server-side only; never expose to a browser or client
- \`DANG_EMBEDDING_BASE_URL\`
- \`DANG_TOKENIZER_JSON\`
- \`DANG_CLAMAV_HOST\`
- OCR engine dependencies and language data configured through \`DANG_OCR_*\`

Queue and worker tuning:

| Setting | Default | Bounds |
|---|---:|---:|
| \`DANG_KNOWLEDGE_WORKER_BATCH_SIZE\` | 4 | 1–10 |
| \`DANG_KNOWLEDGE_WORKER_CONCURRENCY\` | 4 | 1–10 |
| \`DANG_KNOWLEDGE_WORKER_LEASE_SECONDS\` | 600 | 30–1800 |
| \`DANG_KNOWLEDGE_WORKER_HEARTBEAT_SECONDS\` | 120 | Must be shorter than lease |
| \`DANG_KNOWLEDGE_WORKER_POLL_SECONDS\` | 2 | 0.1–60 |
| \`DANG_KNOWLEDGE_WORKER_ID\` | \`dang-knowledge-worker\` | 1–128 characters |

The worker claims no more jobs than its configured concurrency. Each active job renews its lease periodically. If a heartbeat is rejected, the worker cancels processing and does not attempt to publish output.

## Processing lifecycle

1. Claim a bounded batch with PostgreSQL \`FOR UPDATE SKIP LOCKED\`.
2. Download the private Storage object with a strict byte limit and no redirects.
3. Validate trusted tenant/document object-path prefix and file metadata.
4. Scan the file with ClamAV.
5. Extract text; process PDF OCR through the configured OCR adapter.
6. Tokenize and chunk; embed with the configured embedding service.
7. Atomically replace chunks, mark the document \`ready\`, and complete the queue job through the service-role-only, lease-fenced RPC.
8. Persist terminal or retryable failures using bounded exponential backoff.

The queue uses lease tokens to prevent stale workers from publishing chunks after a job has been reclaimed. A successful Storage download or embedding response alone does not mark a document ready.

## Database rollout

The worker requires the knowledge RPC, durable queue and worker-completion migrations to be present in the target database. Apply them only after the authoritative baseline migration sources have been recovered and the complete migration chain has passed clean disposable-database replay. Do not apply these migrations to the canonical DANG Supabase project as part of this code change.
