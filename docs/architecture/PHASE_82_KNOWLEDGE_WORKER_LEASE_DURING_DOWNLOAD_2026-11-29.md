# Phase 82 — Knowledge Worker Lease During Storage Download

Date: 2026-11-29

## Finding

The knowledge worker started its lease heartbeat only after downloading the source object from Supabase Storage. A slow or large download could therefore outlast the job lease before the heartbeat loop began. The worker could continue downloading and then start extraction/embedding after ownership had expired. The final database write was fenced by the job lease, but the stale worker could still consume resources and invoke ingestion providers.

## Changes on the safe integration branch

1. `apps/api/src/dang/knowledge/worker.py`
   - Start the heartbeat immediately after validating claimed-job metadata and before starting Storage download.
   - Race download against heartbeat; if the lease is lost, cancel the download and do not start ingestion.
   - Keep the same heartbeat active throughout extraction/embedding/persistence.
   - Cancel and await all outstanding tasks in the `finally` block.
   - Preserve the existing lease-token fenced database write and fail/defer behavior.

2. `tests/test_knowledge_worker.py`
   - Added a delayed-download test proving heartbeat runs while the object is being downloaded.
   - Added a lease-loss-during-download test proving download is cancelled, ingestion is never invoked, and the worker does not attempt to mark the job failed with a stale lease.
   - Existing processing heartbeat and lease-loss tests remain.

3. `.github/workflows/ci.yml`
   - Added the knowledge worker and queue modules to the targeted Ruff command.
   - Added the worker and queue test modules to the CI test/lint command scope. The workflow already runs the full pytest suite.

## Boundaries preserved

- No SQL or migration was changed.
- No Supabase schema/data or Storage policy was changed.
- No service-role credential or worker deployment setting was changed.
- No n8n, Cloudflare, Neon, payment, secrets, production deployment, PR merge, or default branch was changed.
- No attempt was made to infer or replace the missing canonical database baseline.

## Verification status

GitHub file writes were fetched back and compared exactly. This confirms branch source persistence only. Runtime pytest/Ruff results are not claimed until a GitHub runner actually starts and executes steps. The known GitHub Actions runner-allocation failure remains a separate verification blocker.

## Gate

Source-level lease timing fix and regression tests are committed on the safe integration branch. Phase 82 is not runtime-verified and is not frozen.
