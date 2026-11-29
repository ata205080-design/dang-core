# Phase 87 — Knowledge Processing Resource Bounds

Date: 2026-11-29

## Audit findings

The existing worker and ingestion pipeline already had important protections. They were retained rather than replaced:

- Worker batch requests are serialized per worker instance before claiming jobs.
- A worker claims no more than its configured concurrency (bounded to 1–4).
- The ingestion pipeline has a process-local bounded semaphore for document extraction (default 2, hard maximum 4).
- The extraction semaphore is acquired inside the worker thread. Cancelling the awaiting coroutine does not release the slot while the underlying extraction thread is still running.
- The worker heartbeats during Storage download and ingestion, cancels in-flight work when the lease is lost, and uses a fenced lease for persistence.
- Upload bytes, archive expansion, PDF pages, OCR pixels, OCR output, and OCR process time already have independent limits.

## Gap closed

The extraction semaphore was hard-coded to its class default and could not be tuned through deployment configuration. This made it difficult to lower memory pressure on small instances without changing application code.

## Change on the safe integration branch

1. `apps/api/src/dang/knowledge/runtime_factory.py`
   - Added `DANG_KNOWLEDGE_MAX_CONCURRENT_EXTRACTIONS`.
   - Default is 2 concurrent extraction operations per API/worker process.
   - Accepted range is 1–4; invalid values fail at runtime construction.
   - The validated value is passed to the existing `KnowledgeIngestionPipeline` semaphore.
   - Existing worker concurrency, OCR limits, lease behavior, and pipeline stages are unchanged.

2. `tests/test_knowledge_runtime_factory.py`
   - Added coverage for default value 2, allowed upper value 4, and rejection of 5.

3. CI already includes both the runtime factory and this test module in Ruff/test scope; no workflow modification was needed.

## Deployment tuning

- Keep the default value 2 until memory measurements exist.
- On memory-constrained hosts, set `DANG_KNOWLEDGE_MAX_CONCURRENT_EXTRACTIONS=1`.
- Increase to 3 or 4 only after load testing with representative PDF, JPEG, PNG, DOCX, and XLSX files.
- This is a per-process limit. With multiple replicas, aggregate extraction concurrency is the per-process value multiplied by the number of active processes. Configure each replica accordingly.
- The worker concurrency cap is separate: it bounds claimed jobs, while the extraction semaphore bounds synchronous extraction/OCR work inside one process.

## Remaining verification and limitations

- No production load test or memory profile was available; no RAM safety claim is made from static limits alone.
- The heartbeat protects job ownership, but it is not a universal wall-clock deadline for every downstream provider call. A follow-up source inspection verified that the Gemini embedding adapter has a 30-second request timeout by default and the language detector has a 45-second request timeout by default. These are HTTP request bounds, not a single end-to-end job deadline.
- No changes were made to Supabase schema/data, Storage policies, RAG contracts, ClamAV, n8n, Cloudflare, Neon, payment/ledger, secrets, or production settings.
- No default branch was modified, no PR was merged, and no deployment was triggered.

## Verification status

The runtime factory and test source were fetched back from the safe integration branch and compared exactly. Pytest and Ruff have not been executed in this phase. Phase 87 is implemented at source level but is not runtime-verified or frozen.
