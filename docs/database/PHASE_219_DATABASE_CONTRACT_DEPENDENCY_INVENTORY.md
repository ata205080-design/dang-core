# Phase 219 — Database Contract and Dependency Inventory

Date: 2026-12-02  
Repository: `ata205080-design/dang-core`  
Branch: `feature/backend-architecture-alignment`  
Input design: `docs/database/PHASE_218_INDEPENDENT_CLEAN_INSTALL_BASELINE_DESIGN.md`

## Scope and method

This phase inventories the current branch's 52 timestamped SQL feature migrations and the principal Python persistence adapters. The inventory is a source-level dependency map for designing the independent clean-install baseline. It does not execute SQL, infer production catalog state, or approve any schema object by itself.

The inventory was assembled from the exact branch directory listing, migration source inspection, the baseline manifest/checker, the non-authoritative catalog candidate as a comparison aid only, and the Python Supabase adapters. SQL object declarations and Python RPC/table references were cross-checked by feature area.

**No database, deployment, worker, CI, merge, or production operation was performed.**

## 1. Baseline-owned core objects

The current application contract and downstream feature migrations require the following core objects to be considered by the baseline design. The names below are an inventory, not blanket approval of the candidate snapshot's columns or grants.

| Core relation | Contract consumers / dependency reason |
|---|---|
| `organizations` | Tenant root; referenced by organization-owned rows and tenant-scoped RPCs |
| `organization_members` | Active membership, role resolution, tenant authorization and helper functions |
| `profiles` | User profile and identity lifecycle; account deletion and membership relationships |
| `agents` | Agent configuration and organization ownership |
| `agent_runs` | Durable execution root; tool execution, leases, checkpoints, recovery and lifecycle |
| `tool_registry` | Server-side tool allowlist and risk/role/config resolution |
| `workflow_registry` | Workflow allowlist/reference used by tool execution and recovery |
| `departments` | Organization structure and scoped ownership |
| `user_settings` | User-scoped settings |
| `audit_events` | Security and business audit trail |
| `knowledge_documents` | Tenant-owned source documents and ingestion lifecycle |
| `knowledge_chunks` | Tenant-scoped retrieval corpus and vector/lexical search |
| `conversations` | Tenant/user conversation root |
| `messages` | Conversation message history |

Required design work for each relation: exact columns and types, primary/unique/check constraints, tenant-composite foreign keys, delete/update behavior, indexes, RLS state and policies, explicit grants, and all trigger/function dependencies. The baseline must not blindly copy the generated catalog candidate.

## 2. Feature-owned relations introduced by the 52 migrations

These relations are created by feature migrations and therefore remain in the feature-migration layer unless a later, reviewed dependency decision explicitly moves a foundational object into the baseline.

| Feature relation | Purpose / dependency family |
|---|---|
| `approval_requests` | Approval identity, decision and status |
| `approval_execution_payloads` | Private, approved execution snapshot |
| `agent_run_steps` | Durable step history, recovery and lease fencing |
| `agent_run_leases` | Atomic worker lease and fencing |
| `execution_idempotency` | Tool execution idempotency and reservation lifecycle |
| `agent_run_checkpoints` | Versioned durable-run suspension checkpoint |
| `agent_run_resume_requests` | Idempotent durable-run resume requests |
| `knowledge_ingestion_jobs` | Queued knowledge ingestion and worker leases |
| `conversation_memory` | Versioned conversation memory |
| `agent_message_receipts` | Message append idempotency |
| `agent_conversation_receipts` | Conversation creation idempotency |
| `billing_plans` | Product/pricing plan catalog |
| `organization_subscriptions` | Tenant subscription and provider lifecycle |
| `billing_usage_records` | Metered usage facts |
| `billing_ledger_entries` | Immutable financial ledger |
| `billing_provider_events` | Provider event inbox and deduplication |
| `billing_usage_rates` | Authoritative usage pricing rates |
| `account_deletion_requests` | Account deletion workflow, retry and lease state |
| `agent_operations` | Durable business operation ledger |
| `agent_outbox` | Transactional outbox delivery state |

The baseline must provide only the foundational relations and helper contracts that these feature migrations alter or reference before creating their own objects. The feature-owned relations above must not be duplicated in the baseline unless the migration sequence is deliberately redesigned and replay-tested as a whole.

## 3. Migration families and ordering dependencies

All 52 SQL files in the active branch directory were enumerated. The groups below preserve their timestamp order and identify the dependency families that the baseline must satisfy.

### A. Tool execution, approvals and run recovery
- `20261126180000_dang_tool_execution_persistence.sql`
- `20261126183000_dang_approval_request_creation.sql`
- `20261126190000_dang_approval_decisions.sql`
- `20261126200000_dang_approval_inbox.sql`
- `20261126210000_dang_private_approval_execution_payloads.sql`
- `20261126220000_dang_idempotency_lease_fencing.sql`
- `20261126230000_dang_run_step_recovery.sql`
- `20261126233000_dang_run_step_workflow_reference.sql`
- `20261126240000_dang_atomic_run_leases.sql`
- `20261126250000_dang_recovery_candidate_source.sql`
- `20261128180000_dang_run_step_update_lease_fencing.sql`

Baseline prerequisites: `agent_runs`, `organizations`, active membership/role helpers, and the approved private schema/function ownership model. These migrations introduce approval, step, idempotency and run-lease objects. Run-step writes later depend on lease-fencing helpers/triggers.

### B. Knowledge persistence, ingestion and retrieval
- `20261126260000_dang_knowledge_persistence_and_retrieval.sql`
- `20261126265000_dang_knowledge_rpc_contracts.sql`
- `20261126266000_dang_knowledge_ingestion_queue.sql`
- `20261126267000_dang_private_knowledge_storage.sql`
- `20261126268000_dang_knowledge_worker_completion.sql`
- `20261126269000_dang_knowledge_ingestion_status.sql`
- `20261126270000_dang_multilingual_lexical_normalization.sql`

Baseline prerequisites: tenant root and membership helpers, `knowledge_documents`, `knowledge_chunks`, UUID/cryptographic support and vector capability. Feature migrations add ingestion jobs, worker RPCs, private storage behavior, status and multilingual normalization. Supabase Storage bucket `dang-knowledge` is a platform resource configured outside ordinary PostgreSQL table DDL; it requires a separately specified provisioning and policy contract.

### C. Conversation and memory
- `20261126280000_dang_conversation_memory.sql`
- `20261126290000_dang_conversation_create_idempotency.sql`
- `20261201090000_dang_conversation_receipt_integrity.sql`
- `20261201100000_dang_conversation_assistant_trust_boundary.sql`

Baseline prerequisites: `conversations`, `messages`, `organizations`, `profiles`/auth identity relationship and tenant membership checks. Feature migrations add memory and idempotency receipts, then harden message receipt integrity and the trusted assistant-write boundary.

### D. Billing and Google Play lifecycle
- `20261127090000_dang_billing_foundation.sql`
- `20261127093000_dang_billing_usage_metering.sql`
- `20261127120000_dang_google_play_subscription_lifecycle.sql`
- `20261127130000_dang_google_play_rtdn_processing.sql`
- `20261127140000_dang_google_play_purchase_cancellation.sql`
- `20261127150000_dang_google_play_billing_admin_guard.sql`
- `20261127151000_dang_billing_admin_helper_privileges.sql`
- `20261128170000_dang_google_play_rtdn_ordering.sql`
- `20261201110000_dang_billing_trusted_usage_and_rtdn_status.sql`
- `20261202110000_dang_billing_usage_service_role_only.sql`

Baseline prerequisites: tenant root, active membership/role helper and the approved audit/authorization model. Feature migrations create plans, subscriptions, usage, ledger, provider-event and rate relations, then add provider lifecycle, ordering, trusted metering and service-role-only restrictions. Financial ledger immutability and service-role execution boundaries are mandatory test targets.

### E. Account deletion and privacy lifecycle
- `20261127170000_dang_account_deletion_requests.sql`
- `20261127180000_dang_account_deletion_write_guard.sql`
- `20261128100000_dang_account_deletion_worker_leases.sql`
- `20261128110000_dang_account_deletion_lease_lifecycle.sql`
- `20261128120000_dang_account_deletion_identity_finalization.sql`
- `20261128130000_dang_account_deletion_preflight.sql`
- `20261128140000_dang_account_deletion_resource_adapters.sql`
- `20261201120000_dang_account_deletion_identity_redaction.sql`
- `20261202130000_dang_account_deletion_pending_approval_preflight.sql`
- `20261202140000_dang_account_deletion_execution_snapshot_purge.sql`
- `20261202150000_dang_account_deletion_fenced_mutation.sql`

Baseline prerequisites: `profiles`, `organization_members`, organization/user foreign-key relationships, approval and operation identity contracts where referenced, and a reviewed audit model. Feature migrations own the request/lease/finalization workflow and its fenced resource mutation RPCs. The baseline must not bake in deletion-specific worker state.

### F. Transactional operation ledger and outbox
- `20261129100000_dang_operation_ledger_transactional_outbox.sql`
- `20261129110000_dang_operation_status_read_api.sql`
- `20261129120000_dang_outbox_lease_renewal.sql`

Baseline prerequisites: tenant root, actor identity, active membership checks and audit conventions. Feature migrations create the operation and outbox relations, idempotent acceptance, claim/renew/complete/fail/reconcile RPCs and status reads.

### G. Durable run identity, terminal lifecycle, suspension and resume
- `20261130110000_dang_run_step_lease_takeover.sql`
- `20261130120000_dang_durable_run_identity.sql`
- `20261130130000_dang_durable_run_terminal_lifecycle.sql`
- `20261130140000_dang_durable_run_atomic_suspension.sql`
- `20261130150000_dang_durable_run_atomic_resume.sql`

Baseline prerequisites: `agent_runs`, `organizations`, `organization_members`, identity/role helpers and cryptographic digest support. Feature migrations add atomic identity, terminal lifecycle, checkpoint suspension and generic resume contracts.

**Approval-resume distinction:** the generic `resume_agent_run` contract intentionally accepts only `waiting_for_user` and `paused`; approval waits are excluded and must pass through the approval gate. This is a separate application workflow contract and must not be represented as a generic durable-run resume permission.

### H. Storage MIME and final hardening
- `20261202103000_dang_knowledge_storage_supported_mime_types.sql`

This migration hardens the supported knowledge storage MIME contract. Its baseline dependency is the separately provisioned Storage bucket/policy contract and the knowledge document ownership model.

## 4. Python persistence contract inventory

The inspected Python adapters establish the following database-facing contracts:

| Adapter / module | Relations or RPC families used |
|---|---|
| `integrations/supabase_identity.py` | Reads `organization_members`; authenticates through Supabase Auth |
| `tools/supabase_registry.py` | Reads `tool_registry`; workflow registry references must be checked against runtime workflow consumers |
| `tools/supabase_execution_persistence.py` | Durable run create/claim/renew/release/complete/suspend/resume; approval create/decision/inbox/snapshot; execution idempotency; run-step state |
| `core/harness_persistence.py` | Run-step resume-state and append-only checkpoint writes |
| `knowledge/supabase_repository.py` | Knowledge document create/ingest/fail/status; chunk replacement and vector/lexical search; Storage bucket `dang-knowledge` |
| `conversations/store.py` | Conversation create, user/assistant message append, context retrieval and memory persistence |
| `billing/service.py` and Google Play modules | Trusted usage recording and subscription/provider-event processing |
| `tools/operation_ledger.py` | Operation acceptance, claim/lease/reconcile/status and outbox lifecycle |
| `privacy/adapters.py` and privacy worker modules | Resource inventory, fenced mutation and postcondition verification |

The adapter inventory is intentionally not a substitute for scanning every Python module for direct REST paths, dynamic RPC names, or configuration-driven resources. Before implementation, a final static search must cover the entire Python tree and tests, including dynamically assembled table/RPC identifiers.

## 5. Platform prerequisites and ownership boundaries

The baseline/bootstrap design must explicitly document and provision only application-owned prerequisites while treating these as platform-managed or harness-provided:

- Supabase-managed `auth` schema, `auth.users`, `auth.uid()`, and platform roles `anon`, `authenticated`, `service_role`.
- PostgreSQL extensions actually required by approved SQL: UUID generation, cryptographic digest, and pgvector. The candidate snapshot mentions `pgcrypto`, `uuid-ossp`, and `vector`; exact schema placement and version/availability must be verified against target PostgreSQL 17/Supabase compatibility before finalizing the bootstrap.
- Supabase Storage schema/bucket/policies for `dang-knowledge`, which are not equivalent to ordinary application table DDL.
- Application-owned `private` schema, helper functions, function owners, fixed search paths and grants, which must be designed explicitly and least-privileged.
- No application baseline object may create/replace Supabase platform roles or Auth-managed tables.

## 6. Security and tenant-isolation invariants to encode

1. Every tenant-owned relation has a tenant key and an enforceable tenant boundary.
2. Foreign keys that cross tenant-owned objects use tenant-aware composite keys where needed; no cross-tenant references can be formed by matching only a globally unique row ID.
3. RLS is enabled on every client-exposed tenant relation; policies are operation-specific and use trusted membership/role helpers.
4. Client roles receive only required SELECT/INSERT/UPDATE/DELETE privileges. No broad TRUNCATE grant; no blanket table/function grants.
5. SECURITY DEFINER functions have fixed search paths, reviewed owners, minimal EXECUTE grants, and explicit service-role/authenticated boundaries.
6. Background workers use service credentials only server-side and revalidate tenant membership/authorization where the workflow requires it.
7. Approval, idempotency, audit, operation, lease and destructive mutation state cannot be bypassed with direct client writes.
8. Audit events and financial ledger entries preserve immutability and redact secrets/identity payloads according to their contracts.
9. Storage object paths and policies bind objects to the same tenant/document ownership model as database rows.
10. All destructive and replayable operations have transactionally enforced idempotency and fencing semantics.

## 7. Required follow-up before baseline SQL

The inventory is sufficient to define the next implementation design, but not to start writing production-ready baseline SQL yet. The following items remain explicit gates:

- Complete column-level contract matrix for the 14 core relations, based on application code, feature migration ALTER/REFERENCES statements and approved product contracts.
- Full foreign-key graph, including tenant-composite constraints and delete semantics.
- Complete RLS policy matrix (role × operation × relation), including helper function dependency order.
- Complete grants/sequence/default-privilege matrix and function owner/search_path inventory.
- Exact extension versions/schema placement and pgvector operator/index requirements.
- Supabase Storage bucket and object policy provisioning contract.
- Full Python-tree scan for dynamic REST paths and RPC identifiers, plus tests/fixtures that assume schema objects.
- Disposable PostgreSQL 17/Supabase-compatible harness definition and proof that platform prerequisites are isolated from application baseline SQL.
- Bootstrap runner design with fail-closed target preflight, baseline identity/checksum, partial-failure semantics and repeat invocation behavior.

## Gate result

**Phase 219 source inventory: completed at relation/family level; column-, policy-, grant- and constraint-level verification remains open.** No baseline SQL was authored in this phase. The deployment baseline remains `not_ready`; no readiness claim is made.

Next: **Phase 220 — define the separate bootstrap artifact, checksum marker, target preflight, failure semantics and clean-install orchestration.** Only after that contract is reviewed should baseline SQL implementation begin.
