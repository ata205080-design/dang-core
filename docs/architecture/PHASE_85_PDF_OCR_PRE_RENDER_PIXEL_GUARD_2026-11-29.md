# Phase 85 — PDF OCR Pre-render Pixel Guard

Date: 2026-11-29

## Finding

`TesseractPdfOCRProvider` checked the rendered pixmap's pixel count only after calling PyMuPDF `page.get_pixmap()`. A malicious or malformed PDF page with extreme dimensions could therefore cause a large raster allocation before the configured `max_pixels` guard ran. The post-render check did not prevent the initial allocation pressure.

## Changes on the safe integration branch

1. `apps/api/src/dang/knowledge/ocr.py`
   - Read the PDF page rectangle dimensions before rasterization.
   - Reject non-finite, zero, or negative page dimensions.
   - Calculate expected raster width and height from configured DPI using ceiling rounding.
   - Reject pages whose expected pixel area exceeds `max_pixels` before calling `get_pixmap()`.
   - Retain the post-render pixel check as defense in depth.

2. `tests/test_knowledge_ocr.py`
   - Added a fake oversized PDF page whose `get_pixmap()` fails the test if called.
   - Confirms the page is rejected by the pre-render guard before raster allocation.

3. `.github/workflows/ci.yml`
   - Added the OCR module and OCR tests to targeted Ruff/test scope.

## Boundaries preserved

No OCR engine, Tesseract language configuration, Supabase, Storage, RAG, n8n, Cloudflare, Neon, payment, secrets, or production settings were changed. No migration or database operation was performed. No default branch or PR was modified.

## Verification status

All source/test/workflow/document writes were fetched back and compared exactly. The new regression test is authored but has not been executed. CI runner-allocation failures continue to block runtime verification; no test pass is claimed.

## Gate

Phase 85 source guard and regression test are committed on the safe integration branch. Runtime verification remains pending; not frozen.
