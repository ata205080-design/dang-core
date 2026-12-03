# Phase 221 — Core Relation Column Dependency Matrix v1

Date: 2026-12-03
Repository: `ata205080-design/dang-core`
Branch: `feature/firebase-gemini-chat-first`
Source head reviewed: `272c4a86b54c3dcdb189a235624bc73b099a48e8`

## Scope

This is a source-derived dependency matrix for the 14 candidate core relations. It records columns directly selected, inserted, updated, filtered, or referenced by the active feature migrations and current Python adapters. It is not a full DDL specification and does not establish that the candidate catalog snapshot is authoritative.

No database was connected to or modified. No baseline SQL was created or executed.

## 1. Source-confirmed column dependencies

| Core relation | Columns directly evidenced by active SQL/adapters | Evidence |
|---|---|---|
| `organizations` | `id`, `created_by` | Feature FKs use `id`; account-deletion inventory/preflight checks `created_by` |
| `organization_members` | `organization_id`, `user_id`, `role`, `status` | `SupabaseIdentityProvider` selects all four; billing/operation/account-deletion SQL filters active membership, owner role and successor owner |
| `profiles` | `id` | Account-deletion inventory and delete mutation |
| `agents` | `created_by`, `updated_at`; relation identity is referenced | Account-deletion creator inventory and anonymization mutation |
| `agent_runs` | `id`, `organization_id`, `user_id`, `request_id`, `status`, `request_summary`, `result_summary`, `metadata` | Durable-run RPCs, run-step checks, account-deletion attribution, operation/approval dependencies |
| `tool_registry` | `organization_id`, `tool_key`, `description`, `is_enabled`, `risk_level`, `required_roles`, `config` | Current `SupabaseToolRegistry` direct REST selects |
| `workflow_registry` | No current active table-column contract confirmed | Current registry adapter returns `workflow_id=None`; run-step workflow reference is stored as text and has no FK to this relation |
| `departments` | No current active table-column contract confirmed | No active migration or inspected adapter reference; `department_id` appears only in the non-authoritative catalog candidate |
| `user_settings` | `user_id` | Account-deletion inventory and delete mutation |
| `audit_events` | `organization_id`, `actor_user_id`, `event_type`, `target_type`, `target_id`, `outcome`, `details` | Operation-ledger audit insert and account-deletion actor/target redaction |
| `knowledge_documents` | `id`, `organization_id`, `title`, `source_type`, `source_uri`, `content_hash`, `status`, `metadata`, `created_by`, `updated_at` | Knowledge document create/ingest RPCs, worker status and account-deletion creator attribution |
| `knowledge_chunks` | `organization_id`, `document_id`, `chunk_index`, `content`, `embedding`, `token_count`, `metadata` | Knowledge persistence, chunk replacement and hybrid retrieval SQL |
| `conversations` | `id`, `user_id`, `organization_id`, `title`, `updated_at` | Conversation create, memory, receipts, trust-boundary and account-deletion SQL |
| `messages` | `id`, `conversation_id`, `user_id`, `role`, `content` | Message append, receipt integrity, trust-boundary and conversation memory SQL |

## 2. Important distinction: source references vs approved baseline columns

The table above is a minimum set of source-observed dependencies, not a complete list of each relation's columns. It does not infer defaults, nullability, generated values, data types beyond what is explicit in the active SQL, primary keys, indexes, policies, grants, or delete semantics.

Columns such as `id` for several relations are implied by primary-key/FK use, but their exact type and generation strategy must still be verified from an authoritative source. Do not copy missing columns from the catalog candidate merely to make the matrix look complete.

## 3. Migration-owned changes that must remain in the feature layer

The active migration chain changes existing `public.agent_runs` in three reviewed groups:

1. `20261126180000_dang_tool_execution_persistence.sql`: adds unique `(organization_id, id)`.
2. `20261130120000_dang_durable_run_identity.sql`: adds nullable `request_fingerprint` and its versioned SHA-256 format check.
3. `20261130140000_dang_durable_run_atomic_suspension.sql`: replaces/adds the durable-run status constraint covering the nine lifecycle states.

These are feature-migration-owned changes. Do not duplicate them in the independent baseline.

Other migration-owned composite constraints/indexes include:
- Knowledge ingestion references `knowledge_documents(organization_id, id)`; the required parent uniqueness must be established by the reviewed baseline or a reviewed earlier feature migration, not guessed.
- Conversation receipt integrity adds composite uniqueness/reference structure for `conversations(id, organization_id, user_id)` and `messages(conversation_id, id, user_id)`.
- Durable run/step tables add their own organization-aware foreign keys and unique constraints.

The exact object-creation order and whether each parent key is baseline-owned or feature-owned must be recorded in the complete dependency graph before baseline SQL is authored.

## 4. Candidate relations that should not be silently promoted

### `departments`

The reconstructed catalog candidate includes department data and an `organization_members.department_id` field/FK. Current active migrations and inspected API adapters do not use that relation or field. Until a current product/API contract is found, it is not a required baseline dependency. If a later feature needs it, introduce it in a reviewed feature migration with tenant-safe constraints and tests.

### `workflow_registry`

The candidate includes a workflow registry, but the current `SupabaseToolRegistry` reads only `tool_registry` and returns `workflow_id=None`. The current run-step migration adds a text `workflow_id` field and does not reference `public.workflow_registry`. Do not create a baseline workflow registry solely because it appears in the candidate snapshot.

## 5. Confirmed adapter contracts

- `integrations/supabase_identity.py`: `organization_members(organization_id,user_id,role,status)`; only active membership and allowlisted roles are accepted.
- `tools/supabase_registry.py`: `tool_registry(organization_id,tool_key,description,is_enabled,risk_level,required_roles,config)`.
- `knowledge/supabase_repository.py`: knowledge document/chunk RPC contract; no direct table schema should be inferred solely from RPC argument names.
- `conversations/store.py`: conversation/message persistence is RPC-backed; exact table schema comes from active SQL definitions and receipt constraints.
- `billing/service.py`: trusted `record_billing_usage` RPC; billing tables remain feature-owned.
- `privacy/adapters.py`: inventory/mutation/verification RPCs; the active SQL explicitly references profile, settings, conversations, organization memberships/ownership, runs, audit, agents and knowledge documents.
- `tools/supabase_execution_persistence.py`: durable run, step, idempotency and approval RPCs; these are feature-owned relations except the existing `agent_runs` root.

## 6. Open fields and constraints still requiring authoritative evidence

- Full `organizations` and `profiles` definitions, including identity ownership and delete behavior.
- Full `organization_members` definition, including uniqueness, FK to Auth identity, status vocabulary, role source, and whether department assignment is actually supported.
- Full `agent_runs` definition before feature migrations, including existing columns, primary key, actor identity type, agent relation, and indexes.
- Full `agents`, `user_settings`, and `audit_events` definitions, including immutable audit behavior and FK/delete policy.
- Full `tool_registry` definition, JSON config contract, uniqueness and RLS.
- Full knowledge parent relation constraints, vector type/operator/index requirements, and Storage bucket/object policy contract.
- Full conversation/message base schema and receipt-related unique constraints.
- All helper functions, trigger dependencies, function owners, effective grants, RLS policies and role memberships.
- The intended identity contract remains unresolved at the baseline level: Firebase UID TEXT requirements must be reconciled with current UUID-based Supabase Auth and feature-migration assumptions without silent identity mapping.

## Gate result

**Phase 221 matrix v1: partial, source-observed columns captured.** It narrows the 14-relation candidate set: `departments` and `workflow_registry` are not currently proven baseline dependencies. The remaining full DDL, FK, RLS, grant and identity contracts are still open.

Do not generate baseline SQL yet. Next: finish the FK/unique/delete graph, per-relation RLS/grant matrix, helper-function ownership/search-path matrix, and the Firebase identity decision using authoritative source evidence.
