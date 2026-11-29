# Phase 87 — Knowledge Processing Backpressure

Date: 2026-11-29

## Findings

1. The worker limited jobs per batch, but overlapping calls to the internal batch endpoint could each claim a full batch on the same worker instance.
2. Knowledge ingestion used `asyncio.to_thread` for synchronous extraction. Cancelling the awaiting coroutine does not stop a running thread. If a lease is lost during OCR, the OCR thread may continue after the worker task is cancelled.
3. Worker concurrency was configurable up to ten jobs per process, while a decoded 20-million-pixel RGB image can consume substantial transient memory. There was no separate bound on synchronous extraction threads.
4. Existing OCR subprocess calls already have per-process timeouts; PDF OCR has a document page/time budget, and downloads have a byte cap. This phase preserves those limits rather than changing the OCR algorithms.

## Changes on the safe integration branch

1. `apps/api/src/dang/knowledge/worker.py`
   - Added a per-worker-instance batch lock around claim + processing.
   - Overlapping webhook requests on the same runtime instance cannot multiply active claimed batches.
   - Batch claim size remains bounded by configured worker concurrency.
   - The worker constructor independently enforces the same one-to-four cap, so alternate runtime construction cannot bypass the factory setting.
   - Existing lease heartbeat, lease-loss cancellation, download cap, and fencing behavior are unchanged.

2. `apps/api/src/dang/knowledge/runtime_factory.py`
   - Reduced the allowed per-process worker concurrency ceiling from ten to four.
   - Default remains four; deployments can choose one through four.
   - This is a conservative safety cap pending measured load testing, not a claim that four jobs fit every host's RAM.

3. `apps/api/src/dang/knowledge/ingestion.py`
   - Added a bounded extraction semaphore (default two, allowed one through four).
   - Synchronous document extraction and Tesseract-backed OCR execute under that semaphore.
   - Crucially, the semaphore is acquired and released inside the worker thread. If the async caller is cancelled, the thread retains its slot until extraction actually exits. Repeated lease-loss cancellation therefore cannot create an unbounded number of concurrent abandoned OCR/extraction threads in the same pipeline instance.
   - Existing ClamAV-before-extraction ordering and persistence-after-embedding ordering remain unchanged.

4. `apps/api/src/dang/integrations/ocrmypdf.py`
   - Added explicit cancellation handling for the OCRmyPDF subprocess.
   - On POSIX, the subprocess starts in its own session and cancellation kills its process group, including child OCR processes; the parent process is then awaited/reaped.
   - Timeout and operating-system error cleanup continue to use the same process-tree termination path.

5. Regression tests
   - `tests/test_knowledge_worker.py`: overlapping batch calls are serialized before another claim begins.
   - `tests/test_knowledge_ingestion.py`: six simultaneous ingestion requests never exceed two active extraction threads; invalid extraction concurrency is rejected.
   - `tests/test_knowledge_runtime_factory.py`: worker concurrency above the safe configured cap is rejected.
   - `tests/test_ocrmypdf.py`: caller cancellation kills the POSIX process group and awaits process reaping.

5. `.github/workflows/ci.yml`
   - Existing targeted Ruff and test path lists already include all changed source and test files, including OCRmyPDF; no workflow modification was needed.

## Preserved infrastructure

- No changes to Supabase schema/data/RLS/RPCs, Storage, RAG retrieval semantics, n8n workflows, Cloudflare, Neon, payment/billing, secrets, or production configuration.
- No migration generated or applied.
- No default branch change, PR merge, or deployment.

## Limits and operational notes

- The batch lock and extraction semaphore apply within one worker runtime process. Multiple deployed replicas each have their own limits; aggregate capacity must be sized against actual host memory and CPU.
- OCRmyPDF preprocessing is asynchronous and retains its own process timeout. It is bounded by the per-instance worker batch limit, not the synchronous extraction semaphore.
- A hard process/container memory limit and measured concurrency benchmark still belong in deployment operations. They cannot be proven from repository source alone.
- Cancellation of a running Python thread is not possible; this change bounds the number of such in-flight threads rather than claiming to kill them.

## Verification status

Every changed source, test, and documentation file was fetched back from the safe integration branch and compared exactly. GitHub Actions attempts inspected for the preceding work fail before runner allocation (`runner_id=0`, zero steps). Therefore Ruff and pytest have not executed. No runtime pass is claimed.

## Gate

Source-level backpressure controls and regression tests are committed on the safe integration branch. Load testing, runtime verification, host memory sizing, and deployment validation remain pending. Phase 87 is not frozen.
