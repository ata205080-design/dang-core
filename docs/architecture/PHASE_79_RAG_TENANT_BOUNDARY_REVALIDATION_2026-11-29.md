# Phase 79 — RAG Tenant Boundary Revalidation

Date: 2026-11-29

## Finding

Agent Core requested knowledge using the authenticated active organization ID, but it previously trusted every returned `KnowledgeHit` without independently checking the hit's `organization_id`. A faulty adapter, incorrect query, or future repository regression could therefore place another tenant's content into the planner and response model context.

Database RLS and tenant-scoped retrieval remain necessary; this check is defense in depth at the orchestration boundary.

## Changes

- Agent Core now verifies that every returned knowledge hit belongs to the authenticated active organization before building retrieval context.
- Any cross-tenant hit raises `KnowledgeRetrievalError` and aborts the request before planning, tool dispatch, or final response generation.
- Added a regression test with a foreign-organization hit; it asserts that planner, dispatcher, and responder are never called.
- Existing CI lint scope already includes the changed Agent Core and test files; no workflow change was needed.

## Additional security audit finding — classification policy

The API currently passes `data_classification="internal"` for every Agent Run. The caller cannot supply a trusted organization classification, and no tenant-scoped classification-policy resolver was found in the inspected API/runtime path.

The model router forces local providers only for `restricted` data. Therefore this hardcoded value can allow confidential or restricted organizational content to be routed as internal, depending on configured provider policy.

This is recorded as an unresolved security blocker, not silently changed: accepting a client-supplied lower classification would be unsafe, while forcing all requests to restricted could break cloud-only deployments. The correct fix requires an authoritative tenant policy source and fail-closed resolution before model routing. No such schema or resolver is assumed or fabricated here.

## Verification

- `apps/api/src/dang/core/agent.py`, `tests/test_agent_core.py`, and this document were written only on `integration/dang-backend-safe-consolidation-2026-11-29` and fetched back for exact-content verification.
- No local pytest/Ruff execution is claimed.
- CI runner allocation has repeatedly failed before any job step starts; runtime verification remains pending.

## Safety boundary

No Supabase schema/data/migration, n8n workflow, Cloudflare configuration, Neon resource, payment configuration, secret, production deployment, PR merge, or default branch was changed.

## Gate

Cross-tenant RAG result rejection is implemented at Agent Core. Classification-policy resolution remains a security blocker. Runtime verification remains pending; this phase is not frozen.
