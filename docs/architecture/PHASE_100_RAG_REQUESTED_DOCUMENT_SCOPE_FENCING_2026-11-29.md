# Phase 100 — RAG Requested Document Scope Fencing

Date: 2026-11-29
Branch: `integration/dang-backend-safe-consolidation-2026-11-29`

## Finding

The hybrid retrieval service forwarded the optional `document_id` filter to dense and lexical repository calls, but its own reciprocal-rank fusion layer only rechecked organization identity. A faulty or changed repository adapter could therefore return same-tenant chunks from another document into the fused candidate set despite a document-specific request.

This was not a replacement for document ACL enforcement. It was a defense-in-depth gap in the existing explicit document filter.

## Change

- Pass the requested `document_id` into the fusion layer.
- Reject any dense or lexical hit whose document ID differs from the requested ID.
- Apply this filter before fusion and reranking, so unauthorized/out-of-scope candidates cannot consume the rerank budget or appear in results.
- Preserve organization-level filtering and existing behavior when no document ID is requested.
- Add a regression test where dense and lexical adapters deliberately return chunks from another document; only the requested document's chunk is allowed through.

## Files

- `apps/api/src/dang/knowledge/retrieval.py`
- `tests/test_knowledge_retrieval.py`

## Verification

- Both files were fetched back from the safe branch and expected implementation/test markers were confirmed.
- Tests have been authored but not executed or confirmed passing.
- The commit-run lookup did not expose a workflow run for the test commit; no CI success is claimed.

## Boundaries

No DB schema/data, Storage policy, n8n workflow, Cloudflare config, billing/payment setting, secret, production deployment, PR merge, or default branch was changed.
This change enforces an explicitly requested document filter only; it does not create per-user/per-role document ACLs.
