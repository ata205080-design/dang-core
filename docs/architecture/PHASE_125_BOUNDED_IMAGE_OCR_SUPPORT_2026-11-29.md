# Phase 125 — Bounded JPG/JPEG/PNG OCR Support

Date: 2026-11-29
Repository: ata205080-design/dang-core
Working branch: feature/operation-ledger-outbox

## Scope

Add raster-image text extraction to the existing knowledge ingestion pipeline without changing the upload-size default, database schema, tenant authorization, storage layout, or worker lifecycle.

## Source changes

- Registered `.jpg`, `.jpeg`, and `.png` with their expected MIME types in the document extractor.
- Added a Tesseract image OCR provider that decodes images with Pillow, verifies the actual image format against the filename extension, rejects animated images, applies EXIF orientation, normalizes to RGB/PNG, and invokes Tesseract with a bounded timeout.
- Added a configurable pixel ceiling. Default: 20,000,000 pixels; accepted configuration range: 1,000,000–80,000,000.
- Image OCR uses the configured OCR languages, a maximum 60-second runtime timeout in the production runtime factory, and a 2 MiB per-image OCR output ceiling.
- Wired image OCR into both existing PDF OCR engine configurations. The selected PDF engine remains unchanged; Tesseract is used for raster-image OCR.
- Added optional image OCR to the base document extractor so the existing OCRmyPDF runtime keeps its original `DocumentTextExtractor` type and call contract.
- Added Pillow as an explicit project dependency.
- Kept the existing malware scan before extraction, OCR, embeddings, and persistence.
- Kept the existing 10 MiB default upload limit unchanged.

## Regression coverage added

- PNG, JPG, and JPEG extraction routing and MIME handling.
- Filename extension versus actual image format mismatch.
- Pixel-limit rejection before launching the OCR subprocess.
- Runtime-factory wiring checks for both OCRmyPDF and Tesseract modes.

## Verification status

- Changed source and test files were fetched back from the feature branch and checked for the expected implementation markers.
- Tests have **not** been run successfully in a local environment.
- The latest observed GitHub Actions run for the branch update (run ID 46302402523) completed with failure. Its initial job (141470044905) and rerun job (141470104908) both returned empty step lists; the job logs URL was unavailable. This does not establish a Python test or lint failure; CI execution remains unverified.
- A rerun was requested, but no successful test result is claimed.

## Remaining gates

1. Obtain a functioning CI runner and run the full Python test suite plus Ruff.
2. Verify Tesseract executable and the configured language packs (English, Persian, Arabic) in the target runtime image.
3. Benchmark image decode/OCR memory and latency under realistic concurrent ingestion.
4. Benchmark scanned and digital PDFs at 100 pages; current default OCR limit remains 50 pages.
5. Recover the seven missing canonical historical SQL migrations before database replay or any schema-dependent security verification.

## Explicit non-actions

- No Supabase migration or database mutation was performed.
- No production storage, secrets, or data were changed.
- No worker, scheduler, external integration provider workflow, or webhook was activated.
- No merge, deployment, or release was performed.
- The `main` branch was not intentionally modified.
