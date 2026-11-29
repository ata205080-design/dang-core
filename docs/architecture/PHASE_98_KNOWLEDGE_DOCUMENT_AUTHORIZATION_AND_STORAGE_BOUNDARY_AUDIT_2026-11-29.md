# Phase 98 — Knowledge Document Authorization and Storage Boundary Audit

Date: 2026-11-29
Branch: `integration/dang-backend-safe-consolidation-2026-11-29`
Scope: read-only source audit of knowledge API, repository, retrieval RPC migrations, private Storage policies, and ingestion worker.

## Executive result

The current implementation provides organization-level isolation, but it does not implement per-document or per-user authorization within an organization. A member who can call the retrieval RPC can search all ready documents in that organization. The `document_id` argument is an optional narrowing filter, not an authorization check.

No production or database changes were made. No ACL implementation was added because the canonical baseline migrations are still unrecovered and the authoritative document permission model is not established.

## Evidence

### 1. Retrieval is organization-scoped, not document-ACL-scoped

- `apps/api/src/dang/knowledge/api.py`: `KnowledgeSearchBody` accepts `organization_id`, query, limit and optional `document_id`. It does not resolve or pass a document capability/ACL context.
- `apps/api/src/dang/knowledge/supabase_repository.py`: dense and lexical RPC calls pass organization ID, optional document ID and the caller's bearer token.
- `supabase/migrations/20261126260000_dang_knowledge_persistence_and_retrieval.sql`: both dense and lexical functions require `private.is_org_member(p_organization_id)`, ready document state and optional document ID. Neither function checks creator, visibility, allowed users, allowed roles, department, or document grants.
- `supabase/migrations/20261126265000_dang_knowledge_rpc_contracts.sql`: later dense RPC version preserves organization membership filtering and still has no per-document ACL condition.

Impact: tenant isolation exists in the reviewed retrieval functions, but least-privilege access among employees of the same tenant is not enforced.

### 2. Storage bucket is private, but object reads are organization-wide

- `20261126267000_dang_private_knowledge_storage.sql` sets `dang-knowledge` to `public = false`.
- Its select policy permits any authenticated organization member when the object path has the expected organization/document folder shape.
- Insert, update and delete are restricted to owner/admin/manager/operator roles, but select does not use a document-level permission or creator check.
- The earlier policy version in `20261126260000` also permits organization members to select objects.

Impact: private bucket means unauthenticated/public access is blocked; it does not mean employee-level document confidentiality. A member of the organization can read an object's Storage path if they know or obtain it.

### 3. Worker download uses privileged server credentials

- `apps/api/src/dang/knowledge/worker.py` downloads the object through `SupabaseRestClient.download_storage_object` using the worker's server-side client, not the initiating user's bearer token.
- This is a deliberate worker/service boundary, but Storage RLS is not the worker's authorization gate.
- The worker receives `source_uri` from the claimed job/document row and downloads it from the private bucket. The reviewed worker code does not independently derive and compare the expected `{organization_id}/{document_id}/...` path before download.

Impact: worker processing depends on the integrity of queue/document rows and service credentials. Add an explicit path-to-job binding check before any privileged download as a narrow defense-in-depth fix; do not replace the service-worker design with user tokens.

### 4. Existing creator checks are not a complete ACL model

- Document creation stores `created_by = auth.uid()`.
- RPC versions check creator for beginning ingestion and/or chunk replacement.
- Those checks protect certain ingestion operations, but they do not filter retrieval results or Storage reads.
- The role list used for upload/ingestion is not equivalent to read permission on individual documents.

Impact: creator ownership is present as metadata and used in some write paths, but it is not a complete document visibility policy.

### 5. Schema source limitation

The canonical baseline migrations remain unavailable in the repository history and the inspected live database did not contain the expected canonical objects in the prior reconciliation audit. The knowledge migrations depend on the canonical document/member tables and helper functions. Therefore this phase does not invent ACL columns, tables, policies, or RPCs, and does not attempt a database repair.

## Safe conclusions

1. Current RAG retrieval should be described as organization-member scoped, not document-permission scoped.
2. The private Storage bucket is private from public/anonymous access, but not private between members of the same organization.
3. The privileged ingestion worker is a separate trust boundary and must validate job/document/object-path consistency before download.
4. Do not activate a personal/customer/org combined mode or expose document-level confidentiality guarantees until ACL enforcement is implemented end-to-end.

## Recommended implementation order after canonical schema recovery

1. Recover and verify the exact canonical baseline migrations; map the actual document, membership, role and Storage policy schema.
2. Agree on a minimal document policy model: organization-wide, selected users, selected roles, department, and owner/admin override. Define whether deny overrides grant and how membership/role changes revoke access.
3. Implement one authoritative server-side document authorization predicate and apply it consistently to dense retrieval, lexical retrieval, document status, requeue/ingestion operations, and Storage object read/download.
4. For privileged worker downloads, validate the claimed job's organization/document IDs against the exact Storage object path and document source URI before download; fail closed on mismatch.
5. Ensure retrieval returns only authorized chunks before ranking/reranking; do not rely on post-filtering after top-k retrieval because unauthorized chunks can crowd out permitted results or leak through metadata.
6. Add cross-role and cross-user tests: same-tenant allowed/denied reads, owner/admin override, revocation, archived documents, guessed object paths, dense and lexical parity, worker path mismatch, and no unauthorized chunk content/metadata in responses.
7. Only then enable per-document permissions in the mobile UI.

## Changes and verification

- Changed files: this audit report only.
- Application code: unchanged.
- Supabase/Neon schema or data: unchanged.
- Storage policies/bucket: unchanged.
- n8n workflows, Cloudflare, billing/payment, secrets, deployments: unchanged.
- Tests: not run; this phase is a source audit, not an implementation or test pass.
