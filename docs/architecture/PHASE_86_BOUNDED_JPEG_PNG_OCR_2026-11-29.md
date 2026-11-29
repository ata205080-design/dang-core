# Phase 86 — Bounded JPEG and PNG OCR

Date: 2026-11-29

## Finding

The knowledge ingestion extractor supported text, CSV, PDF, DOCX, and XLSX, but did not accept JPEG or PNG. The PDF OCR provider already used Tesseract, but image documents had no corresponding extraction path.

## Changes on the safe integration branch

1. `apps/api/src/dang/knowledge/ocr.py`
   - Added an explicit image OCR provider contract and `ImageOCRDocumentTextExtractor`.
   - Added JPEG, JPG, and PNG OCR through the existing Tesseract executable.
   - Decode image metadata first, allow only actual JPEG/PNG formats, bind actual format to the filename extension, and reject suffix/MIME mismatches.
   - Verify image structure, check dimensions and total pixel count before loading pixel data, then normalize to RGB PNG for OCR.
   - Retain configured OCR timeout, output-byte limit, language allowlist syntax, and extracted-text character limit.
   - Reject empty or textless images; no untrusted binary image bytes are passed to embeddings or RAG.

2. `apps/api/src/dang/knowledge/runtime_factory.py`
   - Both existing PDF OCR engine modes now expose the image-capable extractor.
   - `ocrmypdf` remains the PDF processor for PDF uploads; Tesseract is used for JPEG/PNG OCR.
   - `tesseract` remains the PDF OCR engine and also handles JPEG/PNG.
   - No OCR engine selection default or PDF processing path was changed.

3. `pyproject.toml`
   - Added Pillow as the bounded image decoder dependency.

4. Regression tests
   - `tests/test_knowledge_ocr.py`: JPEG, JPG, PNG, language forwarding, normalized PNG input, MIME mismatch, real-format/extension mismatch, pre-load pixel rejection, and unavailable Tesseract.
   - `tests/test_knowledge_runtime_factory.py`: both configured PDF engine modes build an image-capable extractor.
   - `tests/test_knowledge_ingestion.py`: verifies malware scanning fails closed before image OCR and persistence.

5. `.github/workflows/ci.yml`
   - Added OCR module and OCR regression tests to targeted Ruff/test scope. Runtime factory and ingestion tests were already in scope.

## Preserved behavior and boundaries

- ClamAV remains the first ingestion stage. Image OCR is never invoked when scanning fails or is unavailable.
- The same chunking, language metadata, embedding, tenant-bound persistence, and RAG retrieval pipeline is reused.
- No new storage bucket, database table, RPC, migration, n8n workflow, Cloudflare route, Neon resource, payment path, or client application was introduced.
- No secrets or production configuration were changed.
- No default branch, PR merge, or deployment was changed.

## Verification status

All source, test, dependency, CI, and documentation changes were fetched back from the safe integration branch and compared exactly. GitHub Actions runs for the latest commits failed before a runner started (`runner_id=0`, zero steps). Therefore pytest and Ruff have not executed, and no runtime pass is claimed.

## Gate

JPEG/PNG OCR source support and regression tests are committed on the safe integration branch. Deployment must install the Pillow dependency and have the configured Tesseract binary plus requested language packs available. Runtime verification and production readiness remain pending; Phase 86 is not frozen.
