# Phase 88 — OCRmyPDF Cancellation Fencing

Date: 2026-11-29

## Finding

The OCRmyPDF processor already enforced an input-byte limit, page-count limit, subprocess timeout, output-byte limit, one OCRmyPDF job, and process-tree termination on timeout. However, if the calling ingestion task was cancelled (for example after a worker lease was lost), `CancelledError` propagated without first terminating the OCRmyPDF subprocess. The subprocess could therefore continue consuming CPU and writing into a temporary directory after the worker had abandoned the job.

## Changes on the safe integration branch

1. `apps/api/src/dang/integrations/ocrmypdf.py`
   - Added an explicit `asyncio.CancelledError` handler around the subprocess wait.
   - If the subprocess was created, cancellation now invokes the existing process-tree termination helper and waits for process exit before re-raising cancellation.
   - Timeout and operating-system error handling remain unchanged.
   - No shell invocation or command construction changes.

2. `tests/test_ocrmypdf.py`
   - Added a hanging subprocess fake.
   - Cancelling the processing task must kill the subprocess before cancellation propagates.

3. `.github/workflows/ci.yml`
   - Added the OCRmyPDF adapter and cancellation test to targeted Ruff/test scope.

## Preserved boundaries

- No changes to PDF parsing policy, OCR language configuration, page/input/output limits, RAG, chunking, embedding, ClamAV ordering, or database persistence.
- No Supabase, Storage, n8n, Cloudflare, Neon, payment, secret, production, or deployment changes.
- No migrations, default-branch updates, merges, or workflow activations.

## Verification status

All three changed files were fetched back from the safe integration branch and compared exactly. GitHub Actions has repeatedly failed before runner allocation (`runner_id=0`, zero steps), so pytest and Ruff have not executed. No runtime pass is claimed.

## Gate

Source-level cancellation fencing and a regression test are committed on the safe integration branch. Linux and Windows process-tree behavior still require runtime testing in the actual deployment environment. Phase 88 is not frozen.
