# Phase 219 — SQL Dependency Inventory Checkpoint

Date: 2026-12-03  
Repository: `ata205080-design/dang-core`  
Branch: `feature/firebase-gemini-chat-first`  
Reviewed head: `171ba524cedd0112139c4bca3139462251e60497`  
Scope: read-only source inspection of every active timestamped feature migration and selected application persistence adapters.

## Result

**The first-pass SQL dependency scan is complete for all 53 active feature migrations on the reviewed branch head. Phase 219 is not complete:** field-level application-contract mapping, full grant/RLS review, and dependency-order validation remain outstanding.

This branch has 53 active files under `supabase/migrations/`, not the 52 files recorded in the earlier Phase 218 design snapshot. The seven archived legacy migration records remain excluded from the active migration inventory and must not be recreated or replayed.

No database was connected to or modified. No migration was executed. No production deployment or worker activation occurred.

## Baseline objects that feature migrations depend on

The scan confirms repeated dependencies on these pre-existing application objects from the 14-object Phase 218 candidate inventory:

| Baseline object | Evidence from feature SQL / application code |
|---|---|
| `public.organizations` | Tenant parent for approval, billing, durable-run and account-deletion workflows |
| `public.organization_members` | Tenant membership checks, billing-admin authorization, durable-run actor binding |
| `public.agent_runs` | Durable execution lifecycle, leases, checkpoints, recovery and account-deletion attribution |
| `public.conversations` | Conversation memory, receipt integrity and account-deletion resource handling |
| `public.messages` | Conversation history and receipt integrity |
| `public.agents` | Account-deletion resource inventory and tenant creator attribution |
| `public.audit_events` | Operation ledger/outbox audit, durable-run resume and actor attribution |
| `public.profiles` | Account deletion and identity cleanup |
| `public.knowledge_documents` | RAG ingestion, retrieval, status, storage and account deletion |
| `public.knowledge_chunks` | Vector and lexical retrieval, ingestion worker completion |
| `public.user_settings` | Account deletion resource inventory |
| `public.tool_registry` | Read by the application Supabase tool-registry adapter |

The Phase 218 candidate inventory also includes `public.departments` and `public.workflow_registry`. Their exact current application-contract usage still needs explicit confirmation before baseline design is finalized.

## Platform-managed prerequisites and non-application schemas

The migration scan identifies dependencies that must be provisioned by the disposable Supabase-compatible test harness, not created or owned by the application baseline:

- `auth.users` and `auth.uid()` for identity and RLS evaluation.
- Platform roles including `anon`, `authenticated`, and `service_role`.
- `storage.buckets`, `storage.objects`, and `storage.foldername()` for private knowledge storage and account-deletion inventory.
- `extensions.vector` and `extensions.vector_dims()` for vector columns and dimensionality checks.
- `extensions.digest()` for durable-run identity/checkpoint hashing.

The baseline must not create or replace these platform-managed schemas, roles, tables, or functions.

## Feature-owned table families introduced or extended by the 53 migrations

The migration sequence introduces or extends the following feature data families. The list is a dependency inventory, not an instruction to create these objects in a baseline; their authoritative definitions remain in their timestamped feature migrations.

- **Approvals and execution safety:** `approval_requests`, `approval_execution_payloads`, `execution_idempotency`, `agent_run_steps`, `agent_run_leases`.
- **Knowledge ingestion:** `knowledge_ingestion_jobs`; existing `knowledge_documents` and `knowledge_chunks` are extended/used by the feature sequence.
- **Conversation integrity:** `conversation_memory`, `agent_message_receipts`, `agent_conversation_receipts`.
- **Billing and Google Play:** `billing_plans`, `organization_subscriptions`, `billing_usage_records`, `billing_ledger_entries`, `billing_provider_events`, `billing_usage_rates`.
- **Account deletion:** `account_deletion_requests`.
- **Transactional operations:** `agent_operations`, `agent_outbox`.
- **Durable-run recovery:** `agent_run_checkpoints`, `agent_run_resume_requests`.

A separate CREATE-vs-ALTER pass is still required before treating this list as the final ownership matrix. In particular, some migrations alter baseline tables while others create new feature tables.

## Dependency and RPC families found in SQL

- **Authorization:** `private.has_org_role(...)`, `private.is_org_member(...)`, and `auth.uid()`.
- **Approvals:** `create_approval_request`, `decide_approval_request`, `list_pending_approval_requests`, `get_approved_approval_execution_snapshot`.
- **Execution idempotency and leases:** `reserve_execution_idempotency`, `complete_execution_idempotency`, `claim_agent_run`, `renew_agent_run_lease`, `release_agent_run_lease`, `record_agent_run_step`, `get_agent_run_resume_state`, `list_recoverable_agent_runs`.
- **Knowledge:** document create/begin/fail/replace RPCs, `search_knowledge_chunks_v2`, `search_knowledge_chunks_lexical`, queue claim/heartbeat/complete/fail RPCs, and `get_knowledge_document_status`.
- **Conversation:** `create_agent_conversation`, `append_agent_message`, `append_agent_assistant_message`, `get_agent_conversation_context`, `save_agent_conversation_memory`.
- **Billing:** `record_billing_usage`, `apply_google_play_subscription`, `apply_google_play_rtdn`, `resolve_google_play_subscription_binding`.
- **Account deletion:** request, lease, finalization, preflight, inventory, mutation, verification and fenced-mutation RPC families.
- **Transactional operations:** `accept_agent_operation`, `claim_agent_outbox`, `complete_agent_outbox`, `fail_agent_outbox`, `claim_agent_operation`, `renew_agent_operation_lease`, `reconcile_expired_agent_operations`, `complete_agent_operation`, `resolve_unknown_agent_operation`, `get_agent_operation_status`.

Selected application adapters were also inspected. They call the knowledge, conversation, durable-run, billing, privacy and approval RPCs by name; identity reads `organization_members(organization_id,user_id,role,status)`; tool registry reads `tool_registry`; storage operations use the Supabase Storage API; and the account-deletion manifest explicitly enumerates baseline and feature-owned resources.

## Security characteristics requiring object-by-object validation

The feature SQL contains tenant-scoped policies, explicit grants/revokes, and numerous privileged RPCs. The next inventory pass must record, for every object and function:

1. Exact columns, types, defaults, generated values, PK/unique/check constraints and tenant-scoped FKs.
2. Every RLS policy, command, role, predicate and `WITH CHECK` expression.
3. Function signature, owner, `SECURITY DEFINER` status, fixed `search_path`, EXECUTE grants and caller role.
4. Trigger definitions and the functions they invoke.
5. Required extensions, indexes and operator classes.
6. Exact migration that creates each feature object versus later migrations that alter it.
7. Application-side read/write/RPC contract and corresponding test coverage.

The reconstructed catalog candidate remains non-authoritative. Its known missing grants/default privileges and other limitations prevent it from being used as baseline SQL.

## Remaining Phase 219 work

- Produce the CREATE-vs-ALTER ownership matrix for all 53 migrations.
- Map all 14 candidate baseline objects to concrete Python/API contracts and current schema expectations.
- Extract all function signatures, trigger bodies, indexes, policies and effective grants into a reviewable matrix.
- Verify all feature migration prerequisites and order, including the first migration's dependency on existing `agent_runs`, `organizations`, `auth.users` and `private.has_org_role(...)`.
- Compare the resulting matrix against the disposable PostgreSQL 17 harness design.

## Gate

**Phase 219 status: IN PROGRESS — SQL reference scan complete; contract/security matrix incomplete.**

Do not create baseline SQL, move the reconstructed candidate into `supabase/migrations/`, alter the canonical Supabase project, change its migration ledger, or activate production workers. Phase 220 bootstrap design remains blocked until the full matrix is reviewed.
