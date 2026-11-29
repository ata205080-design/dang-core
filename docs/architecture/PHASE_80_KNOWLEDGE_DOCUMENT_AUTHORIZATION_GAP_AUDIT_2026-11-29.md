# Phase 80 — Knowledge Document Authorization Gap Audit

Date: 2026-11-29

## Scope

Read-only review of the Agent Core RAG path, knowledge API, Supabase knowledge repository, retrieval/reranking code, and the checked-in knowledge-ingestion migration. No database or infrastructure was changed.

## Confirmed protections

- Agent Core requests knowledge using the authenticated active organization ID.
- Agent Core now rejects any returned hit whose organization ID differs from the active organization.
- The dense and lexical SQL search functions use `SECURITY INVOKER`, constrain rows by `kc.organization_id = p_organization_id`, require `private.is_org_member(p_organization_id)`, and only return documents with `kd.status = 'ready'`.
- Supabase calls use the caller's bearer token, not a service-role token.
- The retrieval fusion layer filters hits by the requested organization.
- Reranker output is constrained to original chunk IDs and canonical original hit content/metadata is retained.

## Confirmed gap: no document-level authorization contract

The inspected knowledge contracts contain organization/document/chunk IDs, content, generic metadata and score, but no document visibility, owner, allowed-user, allowed-role, department, or ACL fields.

The inspected SQL search functions authorize organization membership only. They do not filter by a document visibility or per-user/role ACL. The knowledge API's search request accepts an organization ID and optional document ID; it does not resolve a per-document authorization policy before retrieval. The ingestion path stores filename/content type/size and language metadata, but no enforced document ACL.

Consequently, a member who is permitted to query the organization's knowledge may receive any ready document returned by the organization-wide retrieval functions. This does not prove a cross-organization leak; it is a within-organization least-privilege gap. It is not safe to claim employee-private documents or manager-only document access are enforced by the current inspected RAG path.

## Why no speculative patch was applied

A correct document ACL requires an authoritative schema and policy contract: at minimum a document visibility scope, owner/creator, explicit user/role/department grants, default-deny behavior, and equivalent enforcement in dense search, lexical search, direct document lookup/status, and storage-object access. The original canonical baseline migrations remain unrecovered, and the current knowledge migration depends on baseline tables and RLS. Adding guessed columns or metadata conventions only in Python would not secure SQL retrieval or storage access.

Therefore this phase records a security blocker rather than creating a partial or bypassable ACL. Do not mark employee-private or role-restricted RAG access as complete until the canonical schema is recovered and the policy is enforced at the database/storage boundary, with API checks as defense in depth.

## Required next implementation contract

1. Recover and reconcile the authoritative `knowledge_documents` baseline definition and existing RLS/storage policies.
2. Agree on supported scopes: organization-wide, role/department restricted, owner-only, and explicit user grants (or a smaller explicitly approved set).
3. Default deny for missing/unknown ACL data; no implicit public-within-tenant fallback for sensitive documents.
4. Enforce the same policy in dense and lexical retrieval, document status/requeue/ingestion operations, direct document fetch, and storage access.
5. Keep the final Agent Core organization check and add document-authorization checks before content enters model context.
6. Add negative tests proving an ordinary employee cannot retrieve manager-only/private documents by semantic search, lexical search, explicit document ID, or storage path; add positive tests for authorized roles/users.
7. Verify RLS and storage policies in isolated PostgreSQL/Supabase test environment before deployment.

## Gate

Read-only audit complete. No application or infrastructure changes were made in this phase. Document-level/employee-private authorization remains unverified and is a security blocker. Runtime tests and live policy verification are not claimed.
