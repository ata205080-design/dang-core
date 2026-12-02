# Phase 221 — Database Contract Matrix and Gap Assessment

Date: 2026-12-02  
Repository: `ata205080-design/dang-core`  
Branch: `feature/backend-architecture-alignment`  
Reviewed source head: `d48ee5f3a1844d7ab3f91cf9b16d43544a943f9d`  
Inputs: Phases 218–220

## 1. Scope and evidence boundary

This phase advances the database contract from a relation/family inventory toward an implementation-ready schema specification. It inspected the exact branch tree, all 52 timestamped SQL migration files, and 15 high-value Python persistence/adapter modules.

The branch tree contained 255 Python files under the API source and tests at the reviewed head. The targeted Python inspection covered identity/REST integration, tool registry and execution persistence, harness persistence, knowledge repository, conversation store, billing service, operation ledger, privacy adapters/manifest/finalizer/runner, durable-run logic, and approval orchestration.

This is a static source review. No database was connected, no SQL was executed, no generated catalog was treated as authoritative, and no production or CI operation was performed.

**Gate outcome:** the dependency and security contract is materially better mapped, but the complete column-level matrix is not yet closed. This phase does not authorize baseline SQL authoring or change readiness from `not_ready`.

## 2. Relation ownership matrix

### 2.1 Baseline-owned core relations

The 14 core application relations carried forward from Phase 219 remain the candidate baseline set:

| Relation | Tenant/identity contract to prove | Required contract details still to close |
|---|---|---|
| `organizations` | Tenant root and creator identity | Exact creator nullability/delete rule, unique keys, lifecycle constraints |
| `organization_members` | Composite organization/user membership identity and role/status | Allowed role/status values, unique keys, membership mutation rules |
| `profiles` | Auth user identity | Exact auth FK and delete behavior, profile creation trigger contract |
| `agents` | Organization-owned agent configuration | Tenant composite keys, slug uniqueness, JSON/config constraints |
| `agent_runs` | Durable execution root | Request identity uniqueness, status/state constraints, actor/agent FK behavior |
| `tool_registry` | Server-side tool allowlist | Ownership, enabled state, uniqueness and privilege boundary |
| `workflow_registry` | Server-side workflow allowlist | Ownership, immutable identifiers and uniqueness |
| `departments` | Organization structure | Tenant key, parent/manager references and deletion semantics |
| `user_settings` | User-scoped settings | Auth FK, JSON validation and update policy |
| `audit_events` | Tenant audit record | Append-only semantics, actor retention, allowed writers and read scope |
| `knowledge_documents` | Tenant-owned knowledge source | Tenant/document composite identity, lifecycle and storage reference |
| `knowledge_chunks` | Tenant-scoped retrieval corpus | Composite document FK, embedding dimension/operator/index contract |
| `conversations` | Tenant/user conversation root | User/organization ownership, optional agent relationship and visibility |
| `messages` | Conversation child records | Parent ownership consistency, append/trust boundary and deletion behavior |

This table is an ownership and review checklist, not a declaration that all current definitions are correct. Exact DDL must be derived from approved application behavior and migration dependencies, not copied from an unverified snapshot or test fixture.

### 2.2 Feature-owned relations

The following feature relations must remain in the timestamped feature-migration layer unless a future dependency review explicitly changes ownership and then replays the entire migration chain:

- Execution and approval: `approval_requests`, `approval_execution_payloads`, `agent_run_steps`, `agent_run_leases`, `execution_idempotency`, `agent_run_checkpoints`, `agent_run_resume_requests`.
- Knowledge and conversation: `knowledge_ingestion_jobs`, `conversation_memory`, `agent_message_receipts`, `agent_conversation_receipts`.
- Billing: `billing_plans`, `organization_subscriptions`, `billing_usage_records`, `billing_ledger_entries`, `billing_provider_events`, `billing_usage_rates`.
- Privacy and transactional operations: `account_deletion_requests`, `agent_operations`, `agent_outbox`.

Feature-owned objects are not baseline objects simply because a baseline helper may refer to them later in the migration chain.

## 3. Dependency and invariant matrix

| Area | Database contract evidenced by migration/code inspection | Baseline prerequisite or validation |
|---|---|---|
| Tenant identity | Organization membership is the authorization source used by tenant-scoped RPCs and policies | Exact membership key, active-state semantics, role vocabulary and helper-function behavior |
| Tool execution | Run root, step history, idempotency reservation and lease lifecycle are persisted through RPCs | `agent_runs`, organization/actor relationships, deterministic UUID/digest support and private helper schema |
| Approval | Approval requests and private execution snapshots are feature-owned; decision and inbox operations are RPC-mediated | Actor identity and role helper; private payload access must never be granted directly to client roles |
| Lease fencing | Step writes are guarded by lease-owner/fencing contracts; takeover and renew paths depend on ordered feature migrations | Trigger/function owner, search_path, locking behavior, stale-token rejection and race tests |
| Durable run | Identity, terminal state, suspension checkpoint and resume request are separate feature contracts | `agent_runs`, organization membership, digest capability and exact allowed resume states |
| Knowledge | Documents/chunks are tenant-owned; ingestion queue and worker lifecycle are feature-owned | Tenant composite FK, vector extension/schema/operator class, search functions, bucket/object policy contract |
| Conversations | Conversation/message writes are mediated by RPCs and receipt/idempotency records | User and organization identity, parent ownership, assistant write trust boundary |
| Billing | Ledger, subscriptions, usage, provider events and rates are feature-owned; trusted usage and Google Play event ordering use guarded RPCs | Tenant root, membership helper, audit semantics, append-only ledger and service-role-only usage writes |
| Account deletion | Request/lease/finalization and resource mutation are feature-owned; fenced mutation is RPC mediated | Profiles and membership identity, FK delete graph, approval/operation identity, immutable audit and retry-safe identity semantics |
| Operation/outbox | Durable acceptance, worker claims, lease renewal, completion and reconciliation are RPC-backed | Tenant root, actor identity, role checks and stable idempotency contracts |
| Storage | Knowledge bucket is a Supabase platform resource, not created by ordinary application table DDL | Separate bucket, object path, MIME, size, tenant ownership and storage policy contract |

## 4. RPC contract surface observed in Python

Targeted adapter inspection confirmed these database RPC families are called by the application:

- Durable execution and approvals: `create_or_get_agent_run`, `claim_agent_run`, `renew_agent_run_lease`, `release_agent_run_lease`, `suspend_agent_run`, `resume_agent_run`, `complete_agent_run`, `reserve_execution_idempotency`, `complete_execution_idempotency`, `record_agent_run_step`, `get_agent_run_resume_state`, `create_approval_request`, `get_approved_approval_execution_snapshot`, `list_pending_approval_requests`, `decide_approval_request`.
- Knowledge: `create_knowledge_document`, `begin_knowledge_document_ingestion`, `fail_knowledge_document_ingestion`, `get_knowledge_document_status`, `replace_knowledge_document_chunks_from_worker`, `replace_knowledge_document_chunks`, `search_knowledge_chunks_v2`, `search_knowledge_chunks_lexical`.
- Conversation: conversation store uses an RPC abstraction; exact function-to-payload contracts must be enumerated from the complete store and matching SQL definitions before finalizing the matrix.
- Billing: `record_billing_usage`.
- Transactional operations: `accept_agent_operation`, `claim_agent_outbox`, `renew_agent_outbox_lease`, `complete_agent_outbox`, `fail_agent_outbox`, `claim_agent_operation`, `renew_agent_operation_lease`, `reconcile_expired_agent_operations`, `get_agent_operation_status`, `resolve_unknown_agent_operation`, `complete_agent_operation`.
- Privacy: `inventory_account_deletion_resource`, `mutate_account_deletion_resource_fenced`, `verify_account_deletion_resource`.

This list is a confirmed subset from the inspected adapters, not a complete API catalog. The remaining 240 Python files have not yet been exhaustively scanned for dynamic table names, generic REST paths, indirect RPC dispatch, SQL strings, or schema-qualified identifiers.

## 5. Security and privilege requirements

The 52 SQL files contain RLS policies, explicit grants/revokes, SECURITY DEFINER functions, fixed search_path clauses, triggers, and private-schema helpers. The static scan confirms these controls are present, but presence alone is not a security pass.

The final contract must include a per-object matrix with:

1. RLS enabled/forced state and every policy's command, role, USING and WITH CHECK expressions.
2. Effective privileges for `anon`, `authenticated`, `service_role`, migration owner, and runtime roles; include schema, table, sequence, type and function EXECUTE.
3. Function owner, language, volatility, SECURITY DEFINER state, fixed search_path, EXECUTE grants, and whether the function can cross tenant boundaries.
4. Trigger owner, event/timing, function binding, and whether trigger bypass is possible for any runtime role.
5. Sequence ownership and nextval/currval privileges where identity or serial columns exist.
6. Explicit default privileges, if any; no broad client-role defaults.
7. No client TRUNCATE, no unrestricted private payload access, no direct client mutation of immutable billing/audit state, and no client invocation of worker-only functions.
8. Tenant isolation tests for both row reads and mutation attempts, including cross-tenant foreign-key substitution.

SECURITY DEFINER presence and a search_path clause do not prove safety. Every function body and effective grant set must be reviewed.

## 6. Extensions, types, and platform resources

The migration and adapter scan identifies these explicit compatibility concerns:

- `pgcrypto`/digest capability is required by durable identity and integrity contracts; extension schema placement and exact function qualification must be checked.
- `vector` and the embedding dimension/operator class/index contract are required by knowledge retrieval; validate the supported extension version and schema placement on PostgreSQL 17/Supabase.
- Any additional extension or built-in dependency must be extracted from every migration and verified against the target runtime, not inferred from the test harness.
- Supabase Auth objects, roles, and Storage are platform-managed prerequisites. Application bootstrap must not create or replace them.
- `dang-knowledge` bucket provisioning and object policies require a separate idempotent platform-resource specification and tenant-path authorization tests.

The current test fixture `tests/sql/bootstrap_knowledge_schema.sql` is a test harness fixture, not an authoritative production baseline. Its test-specific role/auth stubs and reduced schema must not be copied as production DDL or treated as complete production grants.

## 7. Outstanding closure items before baseline SQL

The following items remain mandatory and block baseline authoring:

- [ ] Extract exact columns, types, nullability, defaults, generated/identity behavior and check constraints for all 14 core relations from the current authoritative application contract.
- [ ] Build the complete FK graph, including composite tenant keys and ON DELETE/UPDATE behavior; validate no cross-tenant relationship can be formed.
- [ ] Build exact unique/index matrix, including partial indexes, expression indexes and vector index contract.
- [ ] Enumerate all policies by table and compare their expressions to role/membership semantics.
- [ ] Enumerate all grants/revokes/default privileges and calculate effective privileges for every role.
- [ ] Inventory every function and trigger, including owner, search_path, SECURITY DEFINER, EXECUTE grants, dependencies and body-level tenant checks.
- [ ] Complete extension and platform prerequisite version/schema compatibility review.
- [ ] Complete Storage bucket/object policy and MIME/size/path contract.
- [ ] Scan all 255 Python files and relevant configuration for direct REST table paths, generic `rpc(name)` dispatch, SQL text, schema-qualified references and indirect persistence abstractions; reconcile every hit to SQL.
- [ ] Validate every SQL migration's referenced columns/functions against the exact earlier baseline or feature migration that provides them.
- [ ] Produce a machine-readable contract manifest and independent reviewer checklist.

## 8. Phase 221 gate

| Gate | Result |
|---|---|
| Exact branch inventory of 52 migrations | Complete |
| Static scan of all 52 SQL migration sources | Complete |
| Candidate 14-relation baseline ownership set | Confirmed as candidate, not approved DDL |
| Feature relation ownership separation | Complete at relation level |
| Python RPC subset from 15 persistence modules | Confirmed subset |
| Exhaustive Python persistence/REST/RPC scan | Open |
| Exact columns/types/constraints/indexes | Open |
| Complete FK graph | Open |
| Complete RLS/grant/function/trigger matrix | Open |
| Extension and Storage contract | Open |
| PostgreSQL 17 replay | Not started |

**Phase 221 result: partial contract inventory complete; baseline authoring gate remains blocked.** No baseline SQL or runner implementation is authorized by this phase.

## 9. Next step

Continue Phase 221 closure by producing the exact column/FK/index matrix from authoritative schema definitions and the full SQL source, then complete RLS, grants, function and trigger ownership review. Only after these items are independently reconciled should Phase 222 implement the baseline artifact and runner. Phase 223 must replay the baseline plus all 52 feature migrations on disposable PostgreSQL 17 before Phase 224 can consider readiness.

No canonical Supabase connection, database write, migration execution, production deployment, merge, worker activation, or manual CI rerun occurred.
