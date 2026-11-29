# Phase 101 — Knowledge Upload Queue Preflight

Date: 2026-11-29
Branch: `integration/dang-backend-safe-consolidation-2026-11-29`

## Finding
The upload endpoint checked queue availability only after uploading the Storage object and creating the document row. If the queue was unavailable, it returned HTTP 503 after writes, leaving a document and object without an ingestion job.

## Change
- Check queue availability before reading the body and before any Storage or document write.
- Preserve existing enqueue error handling after document creation.
- Add a regression test asserting that queue unavailability returns HTTP 503 and causes no Storage upload, document creation, cleanup, or ingestion.

## Files
- `apps/api/src/dang/knowledge/api.py`
- `tests/test_knowledge_api.py`

## Verification
- Both code and test files were fetched back from the safe branch and expected markers confirmed.
- Tests have been authored but not executed or confirmed passing. No CI success is claimed.

## Boundaries
No database/schema/data, Storage policy, n8n workflow, Cloudflare config, billing/payment configuration, secrets, production deployment, PR merge, or default branch was changed.
