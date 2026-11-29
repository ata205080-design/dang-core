# Phase 81 — Knowledge Storage and Document Operation Authorization Audit

Date: 2026-11-29

## Scope

Read-only review of the knowledge upload, ingestion, status, queue, Supabase Storage client, and checked-in knowledge migration. This audit supplements Phase 80. No database, storage, workflow, or production setting was changed.

## Confirmed controls in checked-in code

- User upload and user cleanup use the caller's bearer access token; the REST client does not substitute a service-role token for these operations.
- Object paths are constructed as `{organization_id}/{document_id}/{filename}`; path segments are validated/URL-encoded by the REST client.
- Document creation RPC `create_knowledge_document` is `SECURITY INVOKER` and requires an authenticated user with one of owner/admin/manager/operator roles.
- Ingestion begin/fail and queue RPCs also check the corresponding organization roles.
- Ingestion status RPC is `SECURITY DEFINER`, but its inspected body requires a non-null authenticated UID and active organization membership, and constrains both organization and document IDs. It returns processing metadata, not document content.
- Dense and lexical search RPCs are `SECURITY INVOKER` and use the caller's token.

## Unverified storage boundary

The checked-in knowledge migration does not create or define policies on `storage.objects`, does not establish the knowledge bucket's privacy setting, and does not include the canonical `knowledge_documents` baseline definition. Repository-wide exact code search did not locate an authoritative knowledge-bucket Storage policy in the inspected repository.

Therefore the intended path prefix `organization_id/document_id/filename` is not, by itself, proof that Supabase Storage enforces tenant and role boundaries. The application upload happens before the document-creation RPC performs its role check; whether an unauthorized user can upload an object, or whether an object can be read/deleted outside its tenant, depends on the missing Storage policies. The code review cannot establish those live policies.

The ingestion worker's `download_storage_object` uses its configured server authorization headers rather than an end-user JWT. That can be an intentional trusted-worker design, but it means the worker is a privileged boundary: job claims, organization/document binding, source URI validation, and worker credentials must be verified together. This audit did not establish the live policy or credential configuration.

## Operation-level observations

- The status RPC allows any active organization member to read basic ingestion status. No document-specific ACL is present in the inspected function.
- Queue and ingestion operations require owner/admin/manager/operator; viewer is excluded.
- There is no document delete/archive API route in the inspected knowledge router.
- Requeue is authorized by the database RPC role check, not by an application-side policy.
- The API upload order (Storage first, metadata/RPC second) makes correct Storage RLS especially important; a failed metadata insert attempts cleanup but cannot be treated as the authorization boundary.

## Required verification before claiming storage security

1. Recover the canonical baseline and actual Storage bucket/policy configuration from the authoritative project or trusted backup.
2. Verify the bucket is private and that SELECT/INSERT/UPDATE/DELETE policies bind the first path segment to an organization the authenticated user belongs to.
3. Apply the agreed document ACL to Storage reads and writes as well as database retrieval; do not rely only on a tenant folder prefix.
4. Verify users cannot upload into another tenant's prefix, read another tenant's object, overwrite an existing object, or delete an object they do not own/manage.
5. Verify the ingestion worker can download only objects referenced by a currently claimed job, with exact organization/document/source-path binding and a least-privilege server credential.
6. Test upload-before-create failure paths and cleanup behavior under denied metadata creation.
7. Test status visibility for the intended role model and add document-level ACL checks if status itself becomes sensitive.

## Gate

The application code has several role checks, but the Storage RLS boundary and canonical document policies are not available in the checked-in source. Storage tenant isolation and employee-private access therefore remain unverified. No speculative policy or migration was added.
