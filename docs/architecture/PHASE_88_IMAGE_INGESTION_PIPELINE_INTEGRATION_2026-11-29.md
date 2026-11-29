# Phase 88 — JPEG/PNG Ingestion Pipeline Integration

Date: 2026-11-29

## Scope

Verify the image path across upload metadata handoff and the existing ingestion pipeline without changing the database schema, Storage policies, worker protocol, RAG contracts, or production infrastructure.

## Findings

- The authenticated upload endpoint stores the original bytes with the request content type, records filename/content type/size metadata, and enqueues the document. It does not synchronously execute OCR.
- The worker retrieves the queued object and passes the stored filename/content type and bytes to the existing ingestion pipeline.
- The ingestion pipeline runs the configured malware scanner before extraction.
- The configured image-aware extractor routes .jpg/.jpeg/.png to bounded Tesseract OCR and rejects content-type or byte-format mismatches.
- OCR text then follows the existing language metadata, chunking, embedding validation, and atomic chunk persistence path.
- Existing CI lint/test scope already includes `tests/test_knowledge_api.py` and `tests/test_knowledge_ingestion.py`; no workflow change was required.

## Regression coverage added

1. API upload handoff test for JPEG, JPG alias, and PNG:
   - creates a valid small image fixture;
   - verifies authenticated upload is accepted and queued;
   - verifies original bytes and MIME are passed to Storage;
   - verifies filename and MIME are persisted in document metadata;
   - verifies synchronous ingestion is not accidentally invoked by the upload endpoint.
2. Ingestion pipeline integration test for JPEG, JPG alias, and PNG:
   - verifies the event order is malware scan → OCR → embedding → persistence;
   - verifies the expected image format and configured OCR languages are passed to OCR;
   - verifies recognized Persian/English text reaches the persisted chunk unchanged.

## Boundaries preserved

- No changes to worker claim/lease/heartbeat semantics.
- No changes to ClamAV configuration or fail-closed behavior.
- No changes to RAG chunk schema, embedding dimensions, tenant scoping, or document authorization.
- No Supabase/Neon schema or data changes.
- No n8n, Cloudflare, payment, secrets, production deployment, PR merge, or default-branch changes.

## Verification status

Both test files were fetched back from the safe integration branch and compared exactly after edits. CI workflow source already includes these test modules. Pytest and Ruff have not been executed in this phase; no claim of runtime success is made. The tests use fake OCR/embedding/repository boundaries to verify orchestration; real Tesseract binary/language-pack availability and deployed Storage/Queue/Worker connectivity still require environment-level verification.

Phase 88 is source-level regression coverage, not runtime-verified or frozen.
