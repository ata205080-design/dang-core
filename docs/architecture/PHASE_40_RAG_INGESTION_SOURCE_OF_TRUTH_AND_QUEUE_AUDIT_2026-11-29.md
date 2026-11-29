# Phase 40 — RAG Ingestion Source-of-Truth and Queue Contract Audit
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope and safety
Read-only review of the active knowledge API routes, SupabaseKnowledgeRepository, ingestion pipeline, worker queue parser, and the source-only RAG SQL migration sequence through 20261128125959.

No source code, SQL, database, Storage bucket, policies, worker, CI, n8n, Cloudflare, or production configuration was changed. No tests were executed and no canonical migration was applied.

## 1. Tenant isolation on retrieval is explicitly enforced in SQL
The active search endpoint accepts organization_id from the request, but passes the caller's Supabase access token to the repository. Both dense and lexical RPCs constrain rows to the requested organization, require ready documents, and call private.is_org_member(p_organization_id). The repository tags returned hits with the requested organization and the retrieval layer rejects hits whose organization does not match.

This is a sound defense-in-depth pattern in the inspected source. It is not a live RLS/E2E proof; the migration source is not confirmed applied to the canonical project.

## 2. Storage path policy is restrictive
The private dang-knowledge bucket is configured non-public. Its Storage policies require the object path to have exactly two folder components (organization UUID/document UUID), and membership or operator-level role as appropriate. The API's normal upload path follows organization_id/document_id/filename. The worker parser independently checks that returned source_uri starts with the exact organization/document prefix and contains only one filename segment.

These checks reduce cross-tenant object access and path traversal risk.

## 3. Direct-ingest endpoint can diverge document content from stored source
The active `POST /v1/knowledge/documents/{document_id}/ingest` endpoint accepts arbitrary request-body bytes and a caller-supplied filename. It calls `begin_knowledge_document_ingestion(document_id)`, then passes those new bytes to the ingestion pipeline.

The inspected begin RPC changes a pending/failed document to processing after role authorization, but it does not bind the supplied bytes to the document's stored `source_uri` or `content_hash`. The ingestion pipeline replaces chunks for that document. Consequently, an authorized organization operator can submit different bytes for a pending/failed document while the document row retains its original source URI and content hash. The RAG chunks can then represent content different from the canonical stored file and hash.

This is an integrity/source-of-truth mismatch. It is not a demonstrated cross-tenant read.

## 4. SQL and worker URI validation are inconsistent
An earlier RAG RPC migration required source_uri to match the exact organization/document/filename path. The later migration 20261128125959 replaces create_knowledge_document and now checks only that source_uri is non-empty and at most 2048 characters.

The API currently constructs the expected path, and the worker's queue parser rejects returned URIs outside the organization/document prefix. However, direct RPC callers can create a document with an arbitrary source_uri and enqueue it; the worker parser then rejects the returned job batch rather than processing that malformed job. Depending on batch ordering, one malformed row can prevent otherwise valid jobs in the same claimed response from being parsed and processed, while the claimed jobs already hold leases.

This is a queue-integrity and operational availability risk. The source-level validation contract should be consistent at the database boundary, not depend only on the Python response parser.

## 5. Worker security controls observed
- Worker claim, heartbeat, failure, and completion are service-role-only in the later migration.
- Claim uses row locking with SKIP LOCKED, bounded lease, incremented attempts, and a new lease token.
- Heartbeat, failure, and chunk replacement check the current lease token and unexpired lease.
- Worker chunk replacement derives organization/document from the claimed job row rather than accepting them from the worker payload.
- Worker job parser validates UUIDs, organization/document path prefix, filename shape, metadata object, and attempt count.

These are useful existing controls and should be retained.

## 6. Safe repair design (not implemented)
1. Decide whether direct-ingest is a supported API. If supported, it must verify the uploaded bytes' SHA-256 against the stored content_hash, or atomically update the canonical file, hash, metadata and chunks as one replacement operation. Do not silently permit content/hash divergence.
2. If direct-ingest is legacy, deprecate or disable it only after caller inventory and an explicit compatibility decision; do not remove it blindly.
3. Restore a strict database-level source_uri contract in a forward-only migration after exact baseline and migration provenance are recovered. Validate organization UUID, document UUID, exactly one non-empty filename segment, no slash/backslash/control characters, and a maximum length.
4. Make worker batch parsing fault-isolated per row or quarantine malformed jobs transactionally so one bad row cannot strand unrelated claimed leases.
5. Add disposable PostgreSQL and API tests for content-hash mismatch, cross-tenant source URI, path traversal, malformed job isolation, valid sibling job processing, lease recovery, and same-document concurrent ingestion.
6. Confirm the complete migration chain and canonical schema before considering any production change.

## Outcome
The core tenant-scoped RAG retrieval and private Storage controls are present in source. Two concrete gaps remain: direct ingestion is not bound to the document's canonical content hash/source, and the latest SQL create-document contract is weaker than the worker's strict URI parser. No changes were made because the canonical migration source chain and live application state still require reconciliation.
