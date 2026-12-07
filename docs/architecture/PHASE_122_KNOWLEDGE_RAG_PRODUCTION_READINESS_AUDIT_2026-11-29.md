# Phase 122 — Knowledge/RAG Production Readiness Audit

Date: 2026-11-29
Repository: ata205080-design/dang-core
Audited branch HEAD before report: a3c646a0cdbf43f6ffc7540553f14252867ceb84

## Scope and method

Read-only source review of the knowledge runtime factory, document extraction, OCR, malware scanning, ingestion pipeline, queue, worker, API, retrieval, and current tests. No application code or database was changed in this phase. Tests were not executed.

## Confirmed implemented capabilities

- User-token authenticated knowledge API routes for upload, status, queue/requeue, and search.
- Tenant and document IDs are passed to repository RPCs; user JWT is used for user-facing repository operations.
- Storage object paths are tenant/document prefixed and queue parsing validates that prefix and rejects path traversal patterns.
- Upload body is streamed with a configured byte limit; empty bodies and invalid content lengths are rejected.
- ClamAV adapter uses INSTREAM, bounded chunks/timeouts, and fail-closed behavior.
- Ingestion order is malware scan → optional PDF OCR → extraction → token-aware chunking → embeddings → repository replacement.
- Embedding vector count, dimensions, and finite numeric values are validated before persistence.
- Repository contract documents atomic replacement of chunks and marking the document ready.
- Hybrid retrieval supports dense and lexical retrieval, tenant consistency filtering, reciprocal fusion, and optional TEI reranking.
- Knowledge worker has a standalone polling entrypoint (dang.knowledge.worker_main) with bounded poll interval and batch size. This is separate from the operation worker endpoint and should not be confused with it.

## Verified product gaps

1. **PPTX extraction is absent.**
   - DocumentTextExtractor.SUPPORTED_TYPES includes PDF, DOCX, XLSX, CSV, TXT/LOG, Markdown and HTML only.
   - No python-pptx dependency is declared in pyproject.toml.

2. **JPG/PNG ingestion is absent.**
   - No image MIME/extensions are registered in the extractor.
   - Current OCR pipeline is PDF-specific. Tesseract implementation renders PDF pages; it is not an image ingestion adapter.

3. **Default upload capacity is 10 MiB.**
   - KnowledgeRuntime.max_upload_bytes defaults to 10 MiB.
   - Runtime factory defaults DANG_KNOWLEDGE_MAX_UPLOAD_BYTES to 10 MiB.
   - Raising this limit requires coordinated ClamAV scan, storage, memory, timeout, and worker capacity review; changing only the API limit would be unsafe.

4. **OCR page default is 50.**
   - Runtime factory defaults DANG_OCR_MAX_PAGES to 50 (configurable up to 500).
   - PDF text extraction separately rejects documents over 500 pages.
   - Therefore the current default does not establish support for OCR of 100-page scanned PDFs.

5. **No production evidence for 100-page document throughput.**
   - Source limits alone do not prove acceptable runtime, memory use, OCR accuracy, chunk count, embedding throughput, or worker lease behavior for 100-page files.
   - A dedicated benchmark/evaluation suite is required before making a commercial capacity claim.

6. **Deployment responsibility differs by worker.**
   - Knowledge ingestion has a standalone polling loop in worker_main.py.
   - Operation execution has a protected internal batch endpoint in app.py; no equivalent autonomous lifecycle loop was verified for that worker.
   - Deployment documentation must define separate worker processes/schedules and health/alerting for both.

## Security and correctness observations

- The pipeline scans the original uploaded bytes before OCR/extraction, which is the correct order for the current design.
- The ClamAV scanner rejects unavailable/invalid scan responses; the pipeline propagates scanner failure before embedding or persistence.
- The worker uses a lease token for atomic repository replacement and runs heartbeat concurrently with ingestion.
- Queue job parsing validates tenant/document identity, lease token, metadata shape, and object path prefix.
- User-facing knowledge repository calls use the user's access token; worker persistence uses the lease-based service path.
- Retrieval filters candidate hits by requested organization before fusion. Database RPC/RLS definitions still need canonical migration recovery and disposable-environment integration tests before this can be declared fully secure.

## Recommended implementation sequence

1. Add PPTX text/table extraction using a maintained library, archive-bomb protections consistent with DOCX/XLSX, and tests for slides, notes policy, tables, malformed archives, and size limits.
2. Add JPG/PNG OCR as a separate bounded image-processing adapter; validate magic bytes, dimensions/pixel count, decoded size, timeouts, and language packs. Do not route images through the PDF-only processor.
3. Set explicit commercial upload tiers instead of globally raising the 10 MiB default. Benchmark storage, ClamAV, extraction/OCR, embeddings, and queue lease duration together.
4. Add 100-page digital PDF and scanned PDF benchmark fixtures, plus 100-page DOCX and large XLSX representative tests. Record throughput, memory, extraction coverage, and failure/retry behavior.
5. Add operational docs and health checks for the knowledge polling worker and operation worker separately.
6. Recover canonical migrations before RLS/RPC/schema changes or production verification.
7. Run focused tests and full CI in a runner-enabled environment; no pass claims until evidence is available.

## Safety status

- No source runtime code changed in this phase.
- No Supabase migration or database operation executed.
- No storage objects, secrets, external integration provider workflows, or worker processes changed.
- No production configuration or deployment changed.
- Tests not run; this is a source audit, not a production-readiness certification.
