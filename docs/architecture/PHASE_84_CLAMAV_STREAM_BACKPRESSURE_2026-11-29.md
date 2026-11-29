# Phase 84 — ClamAV INSTREAM Backpressure

Date: 2026-11-29

## Finding

The ClamAV adapter used the INSTREAM protocol in bounded logical chunks, but it called `StreamWriter.drain()` only after writing every chunk. For a maximum-size document, asyncio's transport buffer could therefore grow toward the full 100 MiB scan payload before flow control was applied. Chunk slicing alone did not bound the pending transport buffer.

## Changes on the safe integration branch

1. `apps/api/src/dang/integrations/clamav.py`
   - Await `writer.drain()` under the existing timeout after each length-prefixed data chunk.
   - Drain the final zero-length INSTREAM terminator separately.
   - Preserve fail-closed behavior, protocol framing, maximum payload checks, and response validation.

2. `tests/test_clamav_scanner.py`
   - Added a fake stream writer that tracks pending bytes and drain calls.
   - Verifies each data chunk is drained before the next chunk is written, the terminator is drained, and pending payload bytes do not grow with the full document size.

3. `.github/workflows/ci.yml`
   - Added the ClamAV adapter to the targeted Ruff command.
   - Added the ClamAV scanner regression test to the CI test/lint scope.

## Security pipeline audit notes

- The ingestion pipeline invokes malware scanning before PDF OCR, extraction, language detection, chunking, embedding, or persistence.
- A scanner exception or unavailable scanner aborts ingestion; the runtime factory requires a ClamAV host when ingestion is enabled.
- Office archive extraction checks member count, encrypted entries, path traversal, symbolic links, per-member and aggregate compression ratios, and total expanded size.
- PDF/OCR code applies input-size, page-count, output-size, OCR timeout, and process-tree termination controls.
- OCRmyPDF is invoked without a shell, with one job and a bounded execution timeout; output is re-opened and validated for encryption, page-count consistency, and extractable text.

## Boundaries preserved

No Supabase, Storage, RAG, n8n, Cloudflare, Neon, payment, secrets, or production configuration changed. No migration or database operation was performed. No default branch or PR was modified.

## Verification status

GitHub writes were fetched back and compared exactly. The new regression test and Ruff scope are committed but have not been executed locally or by a GitHub runner. A CI run with `runner_id=0` and no job steps is not a test result.

## Gate

Phase 84 source change and regression test are committed on the safe integration branch. Runtime verification remains pending; not frozen.
