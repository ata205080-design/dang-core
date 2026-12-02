# Phase 203 — Knowledge Persistence, Storage, and Ingestion Audit

Date: 2026-12-01  
Audited branch: `feature/backend-architecture-alignment`  
Audited head before this report: `49231707f87093ffb0f494cf9c6a6071fcede0ea`  
Scope: source-level audit of the seven knowledge migrations, six associated SQL contract tests, migration inventory, and CI migration/test references. This is not a full audit of all feature migrations or a live canonical database verification.

## 1. Executive result

The knowledge subsystem has a clear tenant-aware design for document metadata, chunk persistence, lexical/vector retrieval, private object storage, and queued ingestion. Worker operations use service-role-only RPCs and lease fencing. The associated SQL tests cover document lifecycle, tenant-scoped retrieval, queue retry, worker completion, status reads, multilingual normalization, and storage RLS.

One concrete product-compatibility gap was found: the final private Storage bucket allowlist does not include PowerPoint (.pptx), JPEG, or PNG MIME types. These uploads will be rejected by Storage even though the broader DANG file-ingestion requirements include those formats. The initial migration briefly allowed `application/octet-stream`, but the later storage-hardening migration replaces the allowlist with a stricter list that still omits those formats.

No cross-tenant SQL bypass was confirmed by source review. The underlying baseline table policies and helper definitions cannot be fully authenticated until the seven original baseline SQL sources are recovered and the exact canonical catalog is checked.

## 2. Exact migration files inspected

1. `supabase/migrations/20261126260000_dang_knowledge_persistence_and_retrieval.sql`
2. `supabase/migrations/20261126265000_dang_knowledge_rpc_contracts.sql`
3. `supabase/migrations/20261126266000_dang_knowledge_ingestion_queue.sql`
4. `supabase/migrations/20261126267000_dang_private_knowledge_storage.sql`
5. `supabase/migrations/20261126268000_dang_knowledge_worker_completion.sql`
6. `supabase/migrations/20261126269000_dang_knowledge_ingestion_status.sql`
7. `supabase/migrations/20261126270000_dang_multilingual_lexical_normalization.sql`

Associated SQL tests inspected:

- `supabase/tests/knowledge_document_lifecycle.sql`
- `supabase/tests/knowledge_ingestion_queue.sql`
- `supabase/tests/knowledge_ingestion_status.sql`
- `supabase/tests/knowledge_ingestion_worker.sql`
- `supabase/tests/knowledge_search_normalization.sql`
- `supabase/tests/knowledge_storage_rls.sql`

## 3. Findings by subsystem

### 3.1 Document persistence and RPC authorization

- Document creation, ingestion start/failure, chunk replacement, and search use SECURITY INVOKER functions.
- The later RPC-contract migration tightens document creation to require a non-null authenticated identity, organization role, document ID, bounded title, SHA-256 content hash, JSON-object metadata, and a storage path bound to the supplied organization/document IDs.
- Chunk replacement locks the document row, verifies tenant and creator identity, validates chunk object shape, non-negative unique ordinals, non-empty content, non-negative token counts, JSON-object metadata, and embedding dimensions before replacing chunks.
- Vector retrieval validates tenant membership, ready document state, embedding dimension compatibility, and a bounded result count. Lexical retrieval applies the same tenant/document visibility constraints.
- The later migration replaces earlier function bodies; its final definitions, not the initial bootstrap definitions, are the relevant source contract.

### 3.2 Private Storage and tenant path isolation

- The `dang-knowledge` bucket is explicitly private with a 100 MiB object-size limit.
- Final object paths are constrained to exactly two folder components: `organization_id/document_id/filename`.
- Read access is limited to active organization members. Insert, update, and delete require owner/admin/manager/operator role.
- The UPDATE policy has both USING and WITH CHECK predicates, so a permitted user cannot update an existing object into a path outside the allowed tenant/document structure.
- Earlier bootstrap policy names are dropped before the final policy set is created.
- The SQL storage test checks member visibility, cross-tenant upload denial, malformed-path denial, viewer read access, viewer upload denial, and viewer delete denial.

**Confirmed functional gap — MIME allowlist:** the final migration allows plain text, Markdown, HTML, CSV, PDF, DOCX, and XLSX, but omits PowerPoint PPTX, JPEG, and PNG. Because the final migration updates the bucket's `allowed_mime_types`, the earlier broad `application/octet-stream` allowance is not retained. If those formats are part of the supported DANG knowledge-ingestion contract, the current bucket configuration blocks them before the ingestion pipeline can process them. A follow-up should add the explicit MIME types `application/vnd.openxmlformats-officedocument.presentationml.presentation`, `image/jpeg`, and `image/png`, with positive and negative upload tests. No migration was changed in this phase.

### 3.3 Ingestion queue and worker fencing

- `knowledge_ingestion_jobs` has a tenant/document composite foreign key, one job per document, bounded attempts, retry availability, lease token/expiry, and a consistency check tying processing status to a live lease tuple.
- RLS is enabled; direct access is revoked from public, anon, and authenticated. Direct table privileges are granted only to service_role.
- Enqueue is SECURITY DEFINER with an empty search_path, requires authenticated identity and an authorized organization role, verifies the document belongs to the supplied organization and was created by the caller, and prevents duplicate job creation.
- Claim is service-role-only, uses `FOR UPDATE SKIP LOCKED`, issues a fresh random lease token, bounds batch size/lease duration, handles expired leases and attempt exhaustion, and updates the document state within the claim transaction.
- Complete/fail operations require the current lease token and an unexpired lease. Retryable failures use bounded exponential backoff; stale tokens cannot complete or fail a reclaimed job.
- Worker heartbeat and worker chunk replacement are service-role-only and explicitly check `auth.role()`. Worker chunk replacement locks the job and document, validates the live lease, replaces chunks, marks the document ready, and completes the job within one transaction.

### 3.4 Status RPC

`get_knowledge_document_status` is SECURITY DEFINER with an empty search_path, explicitly requires `auth.uid()`, checks active membership through the private helper, and joins the job using both organization and document IDs. Execute is granted to authenticated and revoked from public/anon.

### 3.5 Persian/Arabic lexical normalization

- The immutable normalization helper uses a fixed `pg_catalog` search_path.
- It normalizes common Arabic/Persian letter variants, removes listed diacritics/tatweel marks, and collapses whitespace.
- The lexical search function normalizes both query and stored content, scopes by organization and active membership, requires ready documents, and bounds query length/result count.
- SQL tests cover Persian/Arabic normalization and verify lexical search does not return a different tenant's chunk.

## 4. Test coverage and gaps

The six SQL tests exercise the main happy paths and important negative paths. The current Python Quality workflow references all six knowledge SQL tests and all seven knowledge migrations.

Additional regression coverage recommended before production:

1. Storage UPDATE tests should attempt to rename/move an object from an allowed tenant path into a foreign tenant path and verify WITH CHECK rejects it. Also test an authorized same-tenant update.
2. Queue tests should explicitly expire a processing lease, prove a fresh token is issued on reclaim, prove the stale token cannot complete, and exercise the max-attempts terminal branch.
3. Worker tests should explicitly reject an expired lease at completion/heartbeat, not only a token after the job is already completed.
4. Add upload-policy tests for every supported MIME type, including PPTX, JPEG, and PNG after the allowlist is corrected.

These are coverage gaps; they are not claims that the current SQL functions failed their existing tests.

## 5. Inventory and CI reconciliation

A direct GitHub contents inventory of `supabase/migrations` on the audited branch returned:

- 43 timestamped SQL migration files.
- One README file.
- The Python Quality workflow references all 43 tracked migration files exactly once and references the knowledge SQL tests listed above.
- The workflow's actual migration command sequence is dependency-oriented and is not strictly sorted by numeric timestamp. The separate Durable Run workflow comment says its subset is applied in numeric timestamp order, but its command list also jumps between timestamp families. The workflow evidence proves the checked-in sequence completed on the disposable fixture; it does not prove that the prose description of timestamp order is accurate.
- The repository README still says 33 feature migrations; the reconciliation document's later inventory says 39. Both counts are stale relative to the 43 SQL files currently present on this branch.

The automatic CI runs on the audited head `49231707f87093ffb0f494cf9c6a6071fcede0ea` completed successfully: Python Quality #3910, Squid Egress Proxy Runtime #1370, and Durable Run PostgreSQL Contract #248. Python Quality's checked-in workflow includes the 43 migration applications and SQL contract scripts. This validates the current source against its disposable bootstrap fixture, not against the missing historical production baseline.

## 6. Baseline and canonical database boundary

- The seven authoritative historical baseline SQL files remain missing from the repository.
- The disposable bootstrap schema defines baseline-like knowledge tables, policies, and helper functions for tests. It is not proof of the canonical historical schema or its exact RLS/grant/function definitions.
- No canonical Supabase query or mutation was performed in this phase.
- No migration, application code, secrets, Render service, Redis service, or external integration was changed.

## 7. Phase outcome and next steps

- Knowledge migration source audit: **completed for the seven named migrations**.
- Associated six SQL test source review: **completed**.
- Product MIME allowlist gap: **confirmed**; correction and upload regression tests are pending.
- Storage update-path and expired-worker-lease regression coverage: **recommended and pending**.
- Full 43-migration source audit: **not completed**.
- Canonical DB verification and production migration: **not performed**.

Next order:

1. Add the missing supported PPTX/JPEG/PNG MIME types through a reviewed follow-up migration and test the complete upload policy.
2. Add the missing storage-update and expired-lease SQL regression cases.
3. Audit the conversation-memory migration family, then billing/Google Play, account deletion, and remaining lifecycle migrations.
4. Correct migration inventory documentation to 43 feature SQL migrations.
5. Recover the seven original baseline SQL files byte-for-byte, replay the full chain on disposable PostgreSQL 17, then compare the canonical catalog read-only.
6. Keep AgentCore disconnected from Durable Run until the baseline and approval-specific durable-resume gates pass.

PR #7 must remain open, Draft, unmerged, and based on `feature/dang-core-google-audio-integration`. No production migration or deployment without explicit approval.
