# DANG Knowledge Runtime Deployment

This deployment runs the existing knowledge API and durable ingestion worker with a local CPU embedding service and a private ClamAV daemon. It does not activate n8n workflows, apply database migrations, or modify a Supabase project.

## Runtime components

- `api`: FastAPI application created through `dang.app:create_app`; exposes document upload, status, requeue and hybrid-search routes.
- `knowledge-worker`: polls the tenant-scoped Supabase ingestion queue and processes jobs with lease heartbeats and bounded concurrency.
- `embeddings`: Hugging Face Text Embeddings Inference (CPU) serving the local BGE-M3 model.
- `clamav`: private malware scanning daemon with a persistent signature database.
- OCR: OCRmyPDF and Tesseract with English, Persian and Arabic language data inside the API/worker image.

The API is bound to `127.0.0.1` by default. Do not publish the embedding or ClamAV ports to the public internet. Put a TLS reverse proxy in front of the API for remote access. The Compose file explicitly enables `DANG_EMBEDDING_ALLOW_INSECURE_HTTP` only because the TEI endpoint is an un-published service on the private Compose bridge; the Python provider rejects non-loopback HTTP by default everywhere else.

## 1. Provision the model

Install the Hugging Face CLI on the deployment host, then download the complete model snapshot:

```bash
python -m pip install --upgrade huggingface_hub
mkdir -p models/bge-m3
hf download BAAI/bge-m3 --local-dir ./models/bge-m3
```

The directory must contain at least `tokenizer.json`, the model configuration and the model weight files. The tokenizer and the embedding model must come from the same model snapshot. Keep the model directory outside Git and back it up with the deployment artifacts. See the [BGE-M3 model card](https://huggingface.co/BAAI/bge-m3), [TEI supported-model and CPU image documentation](https://huggingface.co/docs/text-embeddings-inference/en/supported_models), and [official ClamAV Docker guidance](https://docs.clamav.net/manual/Installing/Docker.html).

The current database and retrieval RPC contract require exactly 1024 dimensions. BGE-M3's model card specifies 1024 dimensions and multilingual coverage; verify the exact TEI image/model combination with the smoke test below before accepting production documents.

For an offline installation, download the model on a connected machine and securely transfer the complete directory to `models/bge-m3`. The running TEI container is configured for Hugging Face offline mode and will not fetch model files at startup.

## 2. Configure secrets

```bash
cp .env.example .env
```

Set `SUPABASE_URL` and `SUPABASE_SECRET_KEY` in `.env` using the canonical DANG Supabase project credentials. Use only a server-side secret key. Do not commit `.env`, paste the key into logs, or expose it to browser code.

Keep `DANG_EMBEDDING_DIMENSIONS=1024`. Leave `DANG_EMBEDDING_ALLOW_INSECURE_HTTP=false` in the `.env` file; the Compose service definition overrides it to `true` for the private, un-published Docker network only. If the embedding model or dimensions ever change, perform a coordinated schema migration, index rebuild and full document re-embedding; do not change this setting alone.

## 3. Build and start

Validate the Compose configuration first, then build and start the services:

```bash
docker compose -f compose.knowledge.yaml config
docker compose -f compose.knowledge.yaml up -d --build
docker compose -f compose.knowledge.yaml ps
```

The first ClamAV startup may take time to download virus signatures. The API and worker wait for both ClamAV and the embedding service to become healthy. The worker is a separate process and must remain running for queued documents to become ready.

Check API health:

```bash
curl --fail http://127.0.0.1:8000/health
```

## 4. Verify embedding and malware services

Check the embedding service from inside its container:

```bash
docker compose -f compose.knowledge.yaml exec embeddings curl --fail http://127.0.0.1:80/info
```

Then submit a Persian, Arabic and English embedding request to the internal TEI endpoint and confirm that each returned vector contains exactly 1024 finite numeric values. The application adapter also validates dimensions and rejects malformed vectors.

Check ClamAV readiness:

```bash
docker compose -f compose.knowledge.yaml exec clamav clamdscan --ping 1
```

A failed malware scan is fail-closed: the document must not be ingested while ClamAV is unavailable.

## 5. Exercise the document lifecycle

Use a valid Supabase access token for a user who belongs to the target organization. The organization ID is a query parameter and is checked through the tenant-scoped database/storage policies.

Upload a PDF (or another supported file type):

```bash
curl --fail-with-body -X POST -H "Authorization: Bearer $ACCESS_TOKEN" -H "Content-Type: application/pdf" --data-binary @./sample.pdf "http://127.0.0.1:8000/v1/knowledge/documents?organization_id=$ORG_ID&filename=sample.pdf"
```

The upload response contains a document ID and queued job ID. Poll its tenant-scoped status:

```bash
curl --fail-with-body -H "Authorization: Bearer $ACCESS_TOKEN" "http://127.0.0.1:8000/v1/knowledge/documents/$DOCUMENT_ID/status?organization_id=$ORG_ID"
```

Wait for `ready` before retrieval. A terminal extraction, OCR, malware or embedding error must leave the document non-searchable and visible as failed; do not manually mark it ready.

Run a hybrid search:

```bash
curl --fail-with-body -X POST -H "Authorization: Bearer $ACCESS_TOKEN" -H "Content-Type: application/json" -d "{\"organization_id\":\"$ORG_ID\",\"query\":\"مرخصی سالانه\",\"limit\":8}" http://127.0.0.1:8000/v1/knowledge/search
```

The response contains retrieved chunk IDs, document IDs, scores and any degraded retrieval sources. Agent responses also expose the source references used in the model context.

## Optional multilingual reranking

The default stack uses dense + lexical retrieval with reciprocal-rank fusion. To enable the optional cross-encoder reranker when CPU and memory capacity allow, provision the TEI-supported multilingual GTE reranker:

```bash
hf download Alibaba-NLP/gte-multilingual-reranker-base --local-dir ./models/gte-multilingual-reranker-base
docker compose -f compose.knowledge.yaml -f compose.knowledge-reranker.yaml config --quiet
docker compose -f compose.knowledge.yaml -f compose.knowledge-reranker.yaml up -d --build
```

Rerank requests are sent in bounded batches (default 16, maximum 32; up to 200 candidates) to avoid oversized TEI requests. The reranker is a private, un-published TEI service. The overlay opts in to HTTP only across the private Compose bridge; remote HTTP remains rejected by default. The API and worker activate reranking only when `DANG_RERANKER_BASE_URL` is configured. If the reranker is unavailable or returns an invalid ranking, search keeps the validated RRF results and reports `reranker` in `degraded_sources` rather than failing the whole search. Evaluate Persian, Arabic and English ranking quality on a representative, tenant-safe dataset before making it a production default.

TEI documents `Alibaba-NLP/gte-multilingual-reranker-base` as a supported reranker model and publishes a CPU image. See the [TEI supported models and hardware list](https://huggingface.co/docs/text-embeddings-inference/en/supported_models) and the [TEI reranking API contract](https://huggingface.co/docs/text-embeddings-inference/en/quick_tour#re-rankers).

## 6. Operations

```bash
# Follow API and worker logs
docker compose -f compose.knowledge.yaml logs -f api knowledge-worker embeddings clamav

# Stop services without deleting persistent ClamAV signatures
docker compose -f compose.knowledge.yaml down

# Stop and remove the ClamAV database volume only during an intentional reset
# docker compose -f compose.knowledge.yaml down -v
```

Scale workers only after measuring embedding throughput, OCR CPU usage, Supabase connection limits and queue lease duration. Every worker must have a unique `DANG_KNOWLEDGE_WORKER_ID`. The queue's lease fencing is the correctness boundary; do not shorten leases below the worst-case OCR/embedding duration without preserving heartbeats.

## Production acceptance gate

Before enabling this stack for customer data, verify all of the following in a non-production tenant:

1. Model startup succeeds from the local model directory and multilingual embedding responses have 1024 dimensions.
2. ClamAV reports healthy and a harmless test file scans successfully; test malware detection with the standard EICAR test string only in an isolated test environment.
3. English, Persian and Arabic PDFs are extracted/OCR'd correctly, including right-to-left text order.
4. PDF page, byte, expanded-size and processing-time limits are enforced.
5. Upload → private Storage → queue → worker lease/heartbeat → chunks/embeddings → `ready` status completes.
6. Cross-tenant document access and retrieval are denied.
7. A failed embedding service degrades to lexical retrieval; if both channels fail, the API reports retrieval failure rather than fabricated results.
8. Requeue, retry exhaustion, lease loss and duplicate delivery do not create duplicate or partially visible chunks.
9. API, worker, model and ClamAV logs contain no document bodies, access tokens or Supabase secrets.

This repository bundle is deployment configuration, not evidence that the services have been started or that the production Supabase project has been modified. Production activation requires the environment owner to supply credentials and approve the deployment window.
