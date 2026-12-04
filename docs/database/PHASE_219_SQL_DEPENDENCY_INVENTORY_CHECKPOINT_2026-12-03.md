# Phase 219 — SQL Dependency Inventory Checkpoint

Date: 2026-12-03  
Repository: `ata205080-design/dang-core`  
Branch: `feature/firebase-gemini-chat-first`  
Reviewed migration/application source head: `098e1039737b06d350cab330380062c9184f981d`  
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

- `auth.users`, `auth.uid()`, and `auth.role()` for identity, RLS and service-role enforcement.
- Platform roles including `anon`, `authenticated`, and `service_role`.
- `storage.buckets`, `storage.objects`, and `storage.foldername()` for private knowledge storage and account-deletion inventory.
- `extensions.vector` and `extensions.vector_dims()` for vector columns and dimensionality checks.
- `extensions.digest()` for durable-run identity/checkpoint hashing.

The baseline must not create or replace these platform-managed schemas, roles, tables, or functions.

## Feature-owned table families introduced or extended by the 53 migrations

The CREATE-vs-ALTER pass across all 53 files identified 20 feature-owned tables. The migration that first creates each table is:

| First CREATE TABLE migration | Feature-owned tables |
|---|---|
| `20261126180000_dang_tool_execution_persistence.sql` | `approval_requests`, `agent_run_steps`, `execution_idempotency` |
| `20261126210000_dang_private_approval_execution_payloads.sql` | `approval_execution_payloads` |
| `20261126240000_dang_atomic_run_leases.sql` | `agent_run_leases` |
| `20261126266000_dang_knowledge_ingestion_queue.sql` | `knowledge_ingestion_jobs` |
| `20261126280000_dang_conversation_memory.sql` | `conversation_memory`, `agent_message_receipts` |
| `20261126290000_dang_conversation_create_idempotency.sql` | `agent_conversation_receipts` |
| `20261127090000_dang_billing_foundation.sql` | `billing_plans`, `organization_subscriptions`, `billing_usage_records`, `billing_ledger_entries`, `billing_provider_events` |
| `20261127093000_dang_billing_usage_metering.sql` | `billing_usage_rates` |
| `20261127170000_dang_account_deletion_requests.sql` | `account_deletion_requests` |
| `20261129100000_dang_operation_ledger_transactional_outbox.sql` | `agent_operations`, `agent_outbox` |
| `20261130140000_dang_durable_run_atomic_suspension.sql` | `agent_run_checkpoints` |
| `20261130150000_dang_durable_run_atomic_resume.sql` | `agent_run_resume_requests` |

The CREATE-vs-ALTER scan also confirms that `agent_runs` is a pre-existing baseline table: the first feature migration alters it and adds run-step/approval/idempotency structures. Later migrations alter existing feature tables to add fencing, lease, integrity, lifecycle and status fields. The scan found no feature migration creating a replacement `organizations` or `organization_members` table.

Knowledge document and chunk persistence relies on the existing baseline `knowledge_documents` and `knowledge_chunks` objects; the feature migrations add RPCs, policies, storage integration and ingestion queue behavior around them.

## Baseline-table ALTER matrix (all 53 migrations)

A source scan of every active migration found only one pre-existing baseline table modified with explicit `ALTER TABLE`: `public.agent_runs`. The verified changes are:

| Migration | Change to baseline table | Baseline implication |
|---|---|---|
| `20261126180000_dang_tool_execution_persistence.sql` | Adds unique constraint `(organization_id, id)` | Baseline must provide both columns; required by tenant-scoped downstream references |
| `20261130120000_dang_durable_run_identity.sql` | Adds nullable `request_fingerprint` and a format check for null or `sha256:v1/v2:` plus 64 lowercase hex characters | Baseline may omit this feature-owned later column; migration owns its introduction |
| `20261130140000_dang_durable_run_atomic_suspension.sql` | Replaces `agent_runs_status_check` with the nine-state run lifecycle constraint | Baseline's original status constraint must not block the migration; final allowed states are queued, running, waiting_for_approval, waiting_for_user, paused, succeeded, blocked, failed, cancelled |

No active feature migration explicitly alters the other 13 candidate baseline tables. That does not mean they are unused: many are referenced by feature RPCs and foreign keys. It means their new-install table definitions must be sourced from an independently verified current application contract and the SQL dependencies, not copied from the candidate. The `agent_runs` additions above are migration-owned and must not be duplicated in the baseline.

## Dependency and RPC families found in SQL

- **Authorization:** `private.has_org_role(...)`, `private.is_org_member(...)`, and `auth.uid()`.
- **Approvals:** `create_approval_request`, `decide_approval_request`, `list_pending_approval_requests`, `get_approved_approval_execution_snapshot`.
- **Execution idempotency and leases:** `reserve_execution_idempotency`, `complete_execution_idempotency`, `claim_agent_run`, `renew_agent_run_lease`, `release_agent_run_lease`, `record_agent_run_step`, `get_agent_run_resume_state`, `list_recoverable_agent_runs`.
- **Knowledge:** document create/begin/fail/replace RPCs, `search_knowledge_chunks_v2`, `search_knowledge_chunks_lexical`, queue claim/heartbeat/complete/fail RPCs, and `get_knowledge_document_status`.
- **Conversation:** `create_agent_conversation`, `append_agent_message`, `append_agent_assistant_message`, `get_agent_conversation_context`, `save_agent_conversation_memory`.
- **Billing:** `record_billing_usage`, `apply_google_play_subscription`, `apply_google_play_rtdn`, `resolve_google_play_subscription_binding`.
- **Account deletion:** request, lease, finalization, preflight, inventory, mutation, verification and fenced-mutation RPC families.
- **Transactional operations:** `accept_agent_operation`, `claim_agent_outbox`, `complete_agent_outbox`, `fail_agent_outbox`, `claim_agent_operation`, `renew_agent_operation_lease`, `reconcile_expired_agent_operations`, `complete_agent_operation`, `resolve_unknown_agent_operation`, `get_agent_operation_status`.

Selected application adapters were also inspected. The following field-level contracts are directly visible in current Python code:

| Application adapter | Direct contract observed |
|---|---|
| Supabase identity | Reads `organization_members(organization_id,user_id,role,status)`; validates tenant and actor identity before authorizing a request |
| Tool registry | Reads `tool_registry(tool_key)` and `tool_registry(organization_id,tool_key,description,is_enabled,risk_level,required_roles,config)` |
| Billing plan catalog | Reads active `billing_plans` fields: `id,code,name,currency,interval,price_minor,included_usage,features,google_play_product_id`; filters `is_active=true` |
| Knowledge repository | Uses the fixed private Storage bucket `dang-knowledge`; invokes document create/begin/fail/status, worker chunk replacement, vector search and lexical search RPCs |
| Conversation store | Invokes conversation create, message append, assistant append, context retrieval and versioned memory save RPCs with organization, conversation, request and actor identifiers |
| Durable execution persistence | Invokes create-or-get run, claim/renew/release lease, record step, resume state, suspend, resume and terminal-completion RPCs |
| Billing usage service | Invokes `record_billing_usage` with organization, idempotency key, category, quantity, unit, provider, model and metadata |
| Account deletion | The explicit manifest enumerates `profiles`, `user_settings`, `conversations`, `messages`, `organization_members`, `organizations`, `storage.objects`, `storage.buckets`, `agent_runs`, `audit_events`, `agents`, `knowledge_documents`, `approval_execution_payloads`, `approval_requests` and `agent_operations` |

The reconstructed catalog candidate contains matching column names for the identity and tool-registry reads, but it remains a non-authoritative snapshot. This is a consistency clue only, not approval of any column, constraint, grant or policy.

### Additional API adapter contracts verified at the current branch head

- **Organization identity:** `organization_members` is queried by both `organization_id` and authenticated `user_id`, with `status='active'`; the API reads `role` and accepts only `owner, admin, manager, operator, viewer`. The user-token route and server-side worker route are separate; the worker route reads the membership row using the server-held client.
- **Tool registry:** `tool_registry` list query reads `tool_key`; detail query reads `organization_id, tool_key, description, is_enabled, risk_level, required_roles, config`. The JSON config contract includes `execution_provider`, `input_schema`, optional `output_schema`, `version`, `approval_required`, `execution_target_ref`, and `timeout_seconds`. The current adapter sets `workflow_id=None`; it does not read `workflow_registry`.
- **Conversation persistence:** the application uses RPCs `create_agent_conversation`, `append_agent_message`, `append_agent_assistant_message`, `get_agent_conversation_context`, and `save_agent_conversation_memory`, rather than direct PostgREST table writes from this adapter. Both user-scoped and service-side assistant append paths exist and need to retain their separate trust boundaries.
- **Knowledge persistence:** document create/begin/fail/status, chunk replacement and dense/lexical retrieval are RPC-backed. User operations carry the caller access token; worker chunk replacement uses a lease-token RPC without a user token. Storage access is restricted to the fixed `dang-knowledge` bucket.
- **Billing usage:** `record_billing_usage` is called without a user token from trusted server-side code; the SQL function owns pricing, idempotency and ledger writes. Google Play subscription lookup and RTDN state application are service-role-only RPC paths.
- **Departments and workflow registry:** no current Python API adapter read/write contract was found for either candidate table in the inspected source paths. They remain unconfirmed baseline objects; do not create them in a baseline solely because they appear in the reconstructed catalog candidate. Revisit only if an active UI/API or migration dependency is located.

### Conditional baseline dependencies exposed by the catalog candidate

The non-authoritative candidate defines `organization_members.department_id` and a composite foreign key `(organization_id, department_id) -> departments(organization_id, id)`. Therefore, a baseline cannot keep that column/FK while omitting `departments`. The design review must choose one coherent contract: include and fully secure the tenant-scoped departments feature, or omit both the column and FK from the new-install baseline. The candidate also contains department indexes, updated-at triggers and four RLS policies; these must not be copied without the same decision.

The candidate's `workflow_registry` table is described as an organization-approved n8n workflow allowlist, with its own tenant FK, uniqueness/check constraints, updated-at trigger and four RLS policies. The current `SupabaseToolRegistry` does not read it and returns `workflow_id=None`; the active feature migrations also do not create or alter it. Unless an active workflow execution adapter is introduced and reviewed, it should remain outside the initial baseline rather than be included speculatively.

The current account-deletion resource manifest independently lists the user-data tables it operates on and does not include `departments` or `workflow_registry`. It also does not include `tool_registry`, which is currently an organization-owned configuration resource rather than a user-attributed deletion resource. This is supporting evidence for the current API scope, not a decision about future organization-deletion behavior.

This narrows the current application contract map, but it does not complete the full 14-object matrix. In particular, exact columns, keys, FKs, RLS and grants for the remaining tables still require source-provenance review.

## SQL security-object lexical tally

A second lexical pass across all 53 migration files counted:

- 100 `CREATE FUNCTION` declarations.
- 100 `SET search_path` clauses.
- 74 function definitions marked `SECURITY DEFINER`.
- 19 explicit `CREATE POLICY` statements plus one dynamic policy template that generates three tenant-membership policies (22 effective policy objects total). The 18 `ENABLE ROW LEVEL SECURITY` statements include one dynamic loop that enables three table targets, for 20 effective table targets.
- 4 `CREATE TRIGGER` statements.
- 31 `CREATE INDEX` statements.
- 116 `GRANT` and 111 `REVOKE` statements.

The billing-foundation migration uses a dynamic loop to enable RLS and create tenant-membership SELECT policies for `organization_subscriptions`, `billing_usage_records`, and `billing_ledger_entries`; those three generated policies are in addition to the static `billing_plans` policy.

The knowledge Storage sequence defines overlapping policies on `storage.objects` in both `20261126260000` and `20261126267000`. Both migrations define SELECT, INSERT and DELETE policies for the `dang-knowledge` bucket; the later migration also adds UPDATE. Their path and role predicates appear closely aligned, but PostgreSQL's permissive-policy OR behavior means both policy sets are active. The exact equivalence and intended consolidation must be proven with policy-level tests before baseline approval; do not remove either policy as part of this inventory-only phase.

The disposable SQL test `supabase/tests/knowledge_storage_rls.sql` was extended to assert owner update success, cross-tenant rename rejection by `WITH CHECK`, and viewer update denial. The updated test passed in Python Quality run `47113166321` on commit `27ed4b7`. That full run reported 1,112 Python tests passed, 85 SQL contract tests passed, and 53 active migration timestamps verified. The baseline gate still correctly reports `NOT READY`. A separate function-block pass paired all 100 function declarations with their declaration blocks: all 100 include an explicit `SET search_path`, including all 74 `SECURITY DEFINER` functions. A further name-level ACL scan across all 74 `SECURITY DEFINER` declarations found a corresponding same-file `REVOKE ALL ON FUNCTION` and `GRANT EXECUTE ON FUNCTION` statement for each declaration.

A statement-level grant scan across all 53 migrations found 91 explicit `GRANT EXECUTE ON FUNCTION` statements: 59 target `service_role`, 26 target `authenticated`, and 6 target both. No explicit `ALTER FUNCTION ... OWNER TO ...` statements were found. Function ownership therefore currently depends on the role that applies each migration; the clean-install runner must establish and verify the intended migration owner (normally the Supabase migration owner) before treating SECURITY DEFINER ownership as approved.

These are source-level checks only. They do not yet prove exact signature matching, effective inherited privileges, the owner of the deployed functions, or correct caller boundaries. The next pass must validate exact function signatures and effective ACLs on the disposable PostgreSQL target, then inspect policy expressions and trigger bodies individually.

## Runtime identity gap found during application-contract inspection

The current Firebase chat route still wires `EnvironmentMembershipStub` from `DANG_CHAT_MEMBERSHIPS_JSON`, and uses process-local `InMemoryChatQuota`. The chat auth module itself marks the environment membership map as temporary and calls for a future authoritative text-user membership source.

This is server-side configuration rather than client-controlled tenant data, but it is not the authoritative database-backed membership contract and the quota is not shared across multiple API instances. Do not treat this chat path as production-ready tenant authorization or distributed rate limiting. A Firebase-UID-to-DANG-user identity bridge and authoritative membership resolver need a separately designed and tested phase; do not silently map Firebase UID strings to Supabase UUIDs.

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

## Review note — Google Play binding lookup (migration 53)

The newest migration, `20261202160000_dang_google_play_rtdn_binding_lookup.sql`, defines `resolve_google_play_subscription_binding(text,text)` as `SECURITY DEFINER` with a fixed `pg_catalog, public, auth` search path. It checks `auth.role() = 'service_role'`, bounds both lookup inputs, revokes EXECUTE from `PUBLIC`, `anon` and `authenticated`, and grants only `service_role`. The lookup is backed by the unique `(provider, provider_subscription_id)` subscription constraint and the partial unique Google Play product ID index.

Its SQL contract test checks the effective EXECUTE privileges, correct tenant binding, product/subscription mismatch behavior, unknown subscriptions, malformed input, and denial for `anon` and `authenticated`. This is a positive source-level review; the workflow run on the latest head must still pass before it is treated as current CI evidence.

## Latest branch-head CI evidence

At branch head `098e1039737b06d350cab330380062c9184f981d` (2026-12-03), all three required CI workflows completed successfully:

- Python Quality: run `47113809623` — `pytest -q`: 1,112 passed; SQL contract suite: 85 passed; Ruff completed successfully.
- Squid Egress Proxy Runtime: run `47113809143` — native Squid configuration and live proxy security probes passed.
- Google Play RTDN Ordering SQL: run `47113797191` — PostgreSQL RTDN ordering and binding lookup tests passed.

The corresponding push-triggered runs for the same head also passed (`47113796790`, `47113796245`). This confirms the current branch head's automated test gates, but it does not approve the reconstructed database baseline or replace a single clean-install replay of the full migration sequence.

## CI migration coverage

The active migration set contains 53 files. The `python-quality.yml` workflow directly applies 52 of them; the remaining `20261202160000_dang_google_play_rtdn_binding_lookup.sql` is applied and tested by `google-play-rtdn-ordering.yml`. A source scan across all six GitHub Actions workflow files confirms that the union references all 53 active migration paths (53/53).

This is coverage across separate workflow-specific disposable databases, not one clean chronological replay of all 53 migrations from an approved baseline. It therefore does not close the Phase 220 clean-install/replay gate.

## Remaining Phase 219 work

- Complete the remaining baseline-object field/constraint matrix; the full 53-file ALTER scan is complete and identifies only the three migration-owned change groups to `agent_runs` listed above.
- Map all 14 candidate baseline objects to concrete Python/API contracts and current schema expectations; `departments` and `workflow_registry` remain unconfirmed.
- Complete the per-object function signature, trigger, index, policy-expression and effective-grant matrix; current counts and initial RLS review are not a substitute for that review.
- Verify all feature migration prerequisites and order, including the first migration's dependency on existing `agent_runs`, `organizations`, `auth.users` and `private.has_org_role(...)`.
- Compare the resulting matrix against the disposable PostgreSQL 17 harness design.

## Gate

**Phase 219 status: IN PROGRESS — SQL reference scan complete; contract/security matrix incomplete.**

Do not create baseline SQL, move the reconstructed candidate into `supabase/migrations/`, alter the canonical Supabase project, change its migration ledger, or activate production workers. Phase 220 bootstrap design remains blocked until the full matrix is reviewed.
