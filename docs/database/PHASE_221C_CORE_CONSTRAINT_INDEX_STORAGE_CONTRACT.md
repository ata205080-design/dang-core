# Phase 221-C — Core Relation Constraints, Indexes and Storage Contract

Date: 2026-12-02  
Repository: `ata205080-design/dang-core`  
Branch: `feature/backend-architecture-alignment`  
Parent: `fc613c12c33ce6fc5d281f2f92729fb61128a08c`

## Scope and trust boundary

This phase extracts structural details from the repository's reconstructed catalog snapshot and cross-checks the separate knowledge Storage migrations/tests. The snapshot is explicitly non-authoritative; the results are candidate contract data, not a live database assertion and not authorization to apply the snapshot.

## Count correction

A prior progress message stated 142 columns. Recounting the actual CREATE TABLE column declarations across the 14 candidate core tables gives **132 columns**, not 142. This report uses the corrected count. The earlier figure was an overcount from line-level extraction that included non-column declarations.

## Candidate core constraint/index inventory

| Object | Count |
|---|---:|
| Core public tables | 14 |
| Column declarations | 132 |
| Primary-key constraints | 14 |
| Unique constraints | 12 |
| Check constraints | 23 |
| Foreign-key constraints | 26 |
| Standalone indexes | 22 |

The candidate defines composite tenant-aware keys and references in several important places:
- `agents(organization_id, id)` and `departments(organization_id, id)` provide composite targets.
- `knowledge_chunks(organization_id, document_id)` references the matching tenant/document pair.
- `messages(conversation_id, user_id)` references the parent conversation and owner pair.
- `organization_members(organization_id, department_id)` ties department membership to the same organization.
- `agent_runs`, `conversations`, and `knowledge_documents` use composite agent references.

These are positive candidate design signals. Each must still be reconciled with the actual migration chain and all Python read/write payloads.

### Important semantic questions

1. **Nullable composite references:** candidate agent and department references use nullable child IDs with `ON DELETE SET NULL (child_column)`. Confirm PostgreSQL 17 supports the exact column-list action in the target harness and verify that the tenant key remains intact as intended.
2. **Conversation organization nullability:** `conversations.organization_id` is nullable and uses `ON DELETE SET NULL`. Confirm this intentionally supports personal conversations and cannot be used to detach a tenant conversation to bypass tenant controls.
3. **Knowledge chunk uniqueness:** the candidate unique constraint is `(document_id, chunk_index)`, while the FK is tenant-composite. Consider whether uniqueness should include organization_id for consistency and whether the document UUID is globally unique by contract.
4. **Agent-run lifecycle check:** candidate status values are limited to queued/running/succeeded/blocked/failed/cancelled. Reconcile this with the newer durable-run lifecycle statuses and ensure the baseline does not constrain a feature-owned state machine incorrectly.
5. **Messages role check:** candidate roles are user/assistant/system. Confirm tool messages, approval messages or other persisted message variants are not required by the Python conversation contract.
6. **Tool/workflow risk and required_roles:** JSON/config and text-array fields require application-level validation and authorization parity; schema shape alone does not enforce safe tool execution.
7. **Identity sequence:** audit_events uses GENERATED ALWAYS AS IDENTITY. Sequence ownership and effective USAGE/SELECT privileges need explicit role-level tests.
8. **HNSW vector index:** candidate uses `vector(1024)` and cosine HNSW. Confirm the embedding provider dimensions and extension version/opclass match the production ingestion and retrieval contract.

## Storage contract found in feature migrations

Unlike the core snapshot, the Storage contract is explicitly implemented in the feature migration chain.

### Bucket

- ID/name: `dang-knowledge`
- Public: false (private)
- Maximum object size: 104,857,600 bytes (100 MiB)
- Object path shape: `organization_uuid/document_uuid/filename`
- The policy requires exactly two folder components before the filename.
- Organization and document path components are validated as UUID-shaped values.

### Storage RLS

Four policies are created on `storage.objects`:
- SELECT: active organization members.
- INSERT: owner/admin/manager/operator.
- UPDATE: owner/admin/manager/operator, with both USING and WITH CHECK.
- DELETE: owner/admin/manager/operator.

The migration grants SELECT/INSERT/UPDATE/DELETE on storage.objects to authenticated, with tenant and role filtering performed by RLS. This needs a disposable Supabase-compatible test to verify effective platform role behavior; a policy definition alone is not proof of the complete Storage privilege environment.

### MIME allowlist

The latest supported-format migration adds:
- text/plain, text/markdown, text/x-markdown, text/html
- text/csv, application/csv
- application/pdf
- DOCX, XLSX, PPTX
- image/jpeg, image/png

The 2026-12-02 migration explicitly checks that PPTX, JPEG and PNG are present and that the bucket remains private. The earlier Phase 203 report documented the omission before this follow-up migration. The current repository source therefore contains a corrective migration and a matching SQL assertion; it does not, by itself, prove that the migration has run successfully on any live project.

### Storage tests and remaining gaps

The SQL Storage RLS test covers member visibility, cross-tenant upload denial, malformed path denial, viewer read access, viewer upload denial and viewer delete denial. The MIME SQL test asserts the bucket remains private and includes PPTX/JPEG/PNG. Python tests cover user-token upload/delete, service-role download, path traversal rejection and declared/streamed download size limits.

Still required:
- Verify authenticated role effective grants and RLS on PostgreSQL 17/Supabase-compatible disposable infrastructure.
- Add Storage UPDATE tests for cross-tenant path moves and malformed new paths.
- Add direct tests for non-member read, suspended-member access, and manager/operator boundaries.
- Confirm the 100 MiB bucket limit is consistent with API upload/download limits, worker memory limits and ingestion resource ceilings.
- Confirm file extension, MIME and content signature are validated together; client-supplied Content-Type alone is not authoritative.
- Verify orphan cleanup and document deletion semantics for Storage objects.
- Confirm object paths are generated server-side from trusted organization/document IDs and that user-provided filenames are safely normalized.

## Gate

**Phase 221-C: candidate core constraints/index inventory and feature Storage contract source review recorded.**

Still open: authoritative column/FK/index reconciliation, effective grants/default privileges, extension versions, full Python persistence-consumer scan, exact role/tenant tests, and PG17 replay. No SQL was executed; no database or Supabase project was contacted; no migration, deployment, merge, production data, or worker state was changed.
