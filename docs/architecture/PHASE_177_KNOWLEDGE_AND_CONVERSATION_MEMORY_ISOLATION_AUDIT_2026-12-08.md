# Phase 177 — Knowledge Retrieval and Conversation Memory Isolation Audit

Date: 2026-12-08
Branch: `feat/dang-durable-runtime-wiring`
Pull request: #33 (Draft; not merged)

## Knowledge retrieval boundary

- Knowledge search API requires a Supabase bearer token and passes it through to the repository RPC calls.
- Dense and lexical SQL search functions are `SECURITY INVOKER`, use constrained search paths, require a non-null organization ID, enforce active membership with `private.is_org_member`, and constrain both document and chunk rows to the same organization.
- Retrieval supports optional document scoping, bounds query length and result count, and uses the same organization identifier for dense and lexical searches.
- Hybrid fusion drops hits whose organization ID differs from the requested organization. Reranking can only reorder original hit IDs; it cannot inject new chunks or duplicate IDs.
- The repository does not use a service-role token for user retrieval. Worker chunk replacement is a separate lease-based path and explicitly rejects mixing a user token with a worker lease.
- The embedding adapter requires HTTPS or loopback HTTP by default; non-loopback HTTP requires an explicit insecure-transport opt-in. Redirect following is disabled.

## Conversation memory boundary

- The Agent API first verifies the Supabase bearer token and organization membership, then uses the verified organization ID and the same bearer token for conversation persistence.
- Conversation history and memory are scoped to both the authenticated user and organization. A different employee in the same organization cannot read another user's private conversation history through the reviewed RPC contracts.
- The conversation-memory and message-receipt tables enable RLS. Policies bind user ID to `auth.uid()`, verify active organization membership, and verify that the referenced conversation belongs to the same user and organization.
- Conversation RPC functions are `SECURITY INVOKER`, set a constrained search path, derive the actor from `auth.uid()`, and are executable by authenticated users only (not anon/public).
- Message and conversation creation use request IDs and content/title hashes to reject idempotency-key reuse with different content.
- Memory updates use optimistic compare-and-swap versions; stale writers do not overwrite newer summaries.
- Summary generation strips credential patterns before model submission and again before persistence. The summarizer treats messages as untrusted historical data, is instructed not to follow embedded instructions or infer sensitive attributes, and uses the data-classification-aware model router.
- Conversation context is rendered as distinct untrusted historical sections, not as system instructions.

## Document ingestion capability and bounded defaults

The current extractor supports TXT, LOG, Markdown, HTML, CSV, PDF, DOCX, XLSX, PPTX, JPG/JPEG, and PNG. Office archive paths, symlinks, encryption, entry counts, expanded sizes, and compression ratios are bounded/validated. Image OCR uses the configured local OCR provider.

Important configuration note for the previously discussed 100-page documents:
- Text-layer PDF extraction permits up to 500 pages.
- OCR processing defaults to 50 scanned pages, and `DANG_OCR_MAX_PAGES` is configurable from 1 to 500. A 100-page scanned PDF therefore requires setting `DANG_OCR_MAX_PAGES=100`.
- Upload size defaults to 10 MiB and can be raised up to the configured maximum of 100 MiB through `DANG_KNOWLEDGE_MAX_UPLOAD_BYTES`.
- Expanded Office document content and OCR time/output are separately bounded. Raising page or upload limits should be accompanied by capacity testing; no production defaults were changed in this audit.

## Findings

No confirmed cross-tenant read/write path was identified in the reviewed Knowledge and conversation-memory code and SQL contracts. The reviewed design intentionally separates organization knowledge from per-user conversation memory.

This is a source/migration review, not a production database certification. It does not prove that every production migration has been applied or that deployed environment settings match the repository.

## Evidence reviewed

- `apps/api/src/dang/knowledge/api.py`
- `apps/api/src/dang/knowledge/retrieval.py`
- `apps/api/src/dang/knowledge/supabase_repository.py`
- `apps/api/src/dang/knowledge/runtime_factory.py`
- `apps/api/src/dang/knowledge/extractors.py`
- `apps/api/src/dang/knowledge/ocr.py`
- `apps/api/src/dang/conversations/service.py`
- `apps/api/src/dang/conversations/store.py`
- `apps/api/src/dang/conversations/redaction.py`
- `apps/api/src/dang/conversations/summarizer.py`
- `apps/api/src/dang/api/v1/agent.py`
- `supabase/migrations/20261126265000_dang_knowledge_rpc_contracts.sql`
- `supabase/migrations/20261126270000_dang_multilingual_lexical_normalization.sql`
- `supabase/migrations/20261126280000_dang_conversation_memory.sql`
- `supabase/migrations/20261126290000_dang_conversation_create_idempotency.sql`
- `tests/test_conversation_memory.py`, `tests/test_knowledge_api.py`, `tests/test_knowledge_retrieval.py`, and the SQL migration test suite.

## Safety

No production database changes, migrations, secrets, worker activation, deployment, or merge were performed. No document-ingestion defaults were changed.
