# Phase 99 — Knowledge Worker Object Identity Fencing

Date: 2026-11-29
Branch: `integration/dang-backend-safe-consolidation-2026-11-29`

## Objective

Strengthen the privileged knowledge ingestion worker's Storage download boundary without changing the existing worker/service-role architecture.

## Changes

1. Before creating the download task, the worker validates the claimed job's `source_uri`:
   - exactly three path segments;
   - first segment equals the claimed organization UUID;
   - second segment equals the claimed document UUID;
   - final segment equals the filename in the job metadata;
   - filename cannot be empty, dot segments, contain path separators, backslashes, or NUL.
2. Invalid job/object identity fails closed before any Storage request or ingestion call.
3. Added regression tests for:
   - a Storage path pointing at a different document;
   - a path whose basename differs from the job's filename metadata;
   - unsafe filename metadata such as `../secret.pdf`.

The existing lease heartbeat, cancellation behavior, queue failure handling, Storage client, and ingestion pipeline remain intact.

## Files

- `apps/api/src/dang/knowledge/worker.py`
- `tests/test_knowledge_worker.py`

## Verification

- All modified files were fetched back from the safe branch and the expected code/test markers were confirmed.
- GitHub Actions workflow runs for the test commit were not available through the inspected commit-run endpoint; combined status returned no status checks.
- Tests were authored but have not been executed or confirmed passing.

## Boundaries preserved

No Supabase/Neon schema or data, Storage bucket/policies, n8n workflows, Cloudflare settings, billing/payment configuration, secrets, production deployment, PR merge, or default branch was changed.
