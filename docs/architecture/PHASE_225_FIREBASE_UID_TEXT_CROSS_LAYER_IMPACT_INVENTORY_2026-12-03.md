# Phase 225 — Firebase UID TEXT Cross-Layer Impact Inventory

Date: 2026-12-03  
Repository: \`ata205080-design/dang-core\`  
Branch: \`feature/firebase-gemini-chat-first\`  
Reviewed source head: \`23bb07866e9f56c133b7ddb469ba90faf2f7b3f5\`

## Result

**Identity conversion is a cross-layer migration, not a chat-only adapter change.** The current Firebase chat path uses a bounded string UID, while the active Supabase identity, feature SQL, RPC contracts and persistence adapters use UUID user identities.

The inventory below confirms the impact areas. It does not authorize a schema rewrite or identity bridge.

No live database was queried or modified. No migration was applied. No baseline SQL was generated. No production membership resolver was enabled.

## 1. Identity contract currently implemented

### Firebase chat

- \`FirebaseTokenVerifier\` verifies the Firebase ID token and returns a string UID.
- UID validation requires a non-empty, trimmed string no longer than 128 characters.
- \`ChatPrincipal.user_id\` is \`str\`.
- \`EnvironmentMembershipStub\` maps Firebase UID to an organization string and role from server-only configuration.
- The client cannot submit \`organization_id\` or role.
- This allow-list is explicitly temporary and does not provide database-backed revocation.

### Existing Supabase identity

- \`AuthenticatedOrganizationUser.user_id\` and \`organization_id\` are UUID.
- \`SupabaseIdentityProvider.authenticate_user()\` parses \`auth.users.id\` as UUID.
- Membership lookup filters \`organization_members.organization_id\` and \`user_id\`, requires \`status='active'\`, and reads \`role\`.
- The membership relation uses UUID \`user_id\`; feature SQL references \`auth.uid()\`, which is UUID-oriented.
- The Firebase chat endpoint does not call this Supabase identity provider.

## 2. SQL impact confirmed in active feature migrations

The read-only scan covered all 53 active timestamped migration files. The following feature-owned identity dependencies were directly observed:

| Migration / relation | Current user identity contract | Required impact if Firebase UID TEXT is canonical |
|---|---|---|
| \`20261126180000_dang_tool_execution_persistence.sql\` / \`approval_requests\` | \`requester_id uuid\`, \`approver_id uuid\`, both referencing \`auth.users(id)\` | Convert actor columns and remove/redefine Auth-user FKs |
| \`20261126280000_dang_conversation_memory.sql\` / \`conversation_memory\`, \`agent_message_receipts\` | \`user_id uuid\` referencing \`auth.users(id)\` | Convert user keys, uniqueness and RLS predicates |
| \`20261126290000_dang_conversation_create_idempotency.sql\` / \`agent_conversation_receipts\` | \`user_id uuid\` referencing \`auth.users(id)\` | Convert receipt ownership and idempotency scope |
| \`20261127170000_dang_account_deletion_requests.sql\` / \`account_deletion_requests\` | \`user_id uuid\` referencing \`auth.users(id)\`; RPC captures \`auth.uid()\` into UUID | Convert request owner, worker payloads, preflight and deletion RPCs |
| \`20261129100000_dang_operation_ledger_transactional_outbox.sql\` / \`agent_operations\` | \`actor_user_id uuid\` referencing \`auth.users(id)\` | Convert actor attribution and operation idempotency scope |
| \`20261130120000_dang_durable_run_identity.sql\` | \`p_actor_id uuid\`; membership check compares UUID \`user_id\` | Convert actor parameter and persisted run identity without changing UUID run/org/request IDs |
| \`20261130140000_dang_durable_run_atomic_suspension.sql\` / \`agent_run_checkpoints\` | \`actor_id uuid\` referencing \`auth.users(id)\`; RPC takes UUID actor | Convert checkpoint actor and snapshot comparisons |
| \`20261130150000_dang_durable_run_atomic_resume.sql\` / \`agent_run_resume_requests\` | \`actor_id uuid\` referencing \`auth.users(id)\`; RPC takes UUID actor | Convert resume actor, idempotency and audit attribution |
| \`20261201100000_dang_conversation_assistant_trust_boundary.sql\` | trusted assistant append accepts \`p_user_id uuid\` | Convert trusted write boundary to the canonical identity type |
| \`20261201120000_dang_account_deletion_identity_redaction.sql\` | Account-deletion RPCs continue to accept \`p_user_id uuid\`; approval and operation attribution use UUID | Convert deletion inventory, preflight, redaction and finalization contracts |
| \`20261202130000_dang_account_deletion_pending_approval_preflight.sql\` | \`p_user_id uuid\` compared to approval requester | Convert pending-approval preflight and cross-domain actor joins |
| \`20261202140000_dang_account_deletion_execution_snapshot_purge.sql\` | \`p_user_id uuid\` compared to approval and operation actors | Convert snapshot purge and deletion mutation identity |
| \`20261202150000_dang_account_deletion_fenced_mutation.sql\` | Fenced mutation wrapper accepts \`p_user_id uuid\` | Convert wrapper identity while preserving UUID request/lease identifiers |

The pre-existing core relations are also UUID-based for identity: \`profiles.id\`, \`organization_members.user_id\`, \`user_settings.user_id\`, \`conversations.user_id\`, \`messages.user_id\`, \`agent_runs.user_id\`, \`organizations.created_by\`, \`agents.created_by\`, \`audit_events.actor_user_id\`, and \`knowledge_documents.created_by\`. Their authoritative base DDL is not present in the active feature migration chain.

The feature-owned non-user identifiers must remain distinct: organization, conversation, message, request, approval, operation, run, document, lease and idempotency identifiers are UUID where their current contracts specify UUID. A global UUID-to-TEXT replacement would be incorrect.

## 3. Python adapter impact confirmed

| Adapter / model | Current UUID user identity usage |
|---|---|
| \`integrations/supabase_identity.py\` | Auth user IDs and \`AuthenticatedOrganizationUser.user_id\` are UUID; membership rows are parsed as UUID |
| \`privacy/adapters.py\`, \`privacy/finalizer.py\` | Account-deletion \`user_id\` is UUID and is passed to inventory, mutation, verification and Auth deletion |
| \`conversations/store.py\` | User ID arguments and message receipt ownership are UUID |
| \`core/durable_run.py\` | \`actor_id\` is UUID; run, organization, request and lease identifiers are also UUID and must remain separately typed |
| \`tools/supabase_execution_persistence.py\` | Actor, requester and approver IDs are UUID; operation/run/approval identifiers are also UUID |
| \`tools/operation_ledger.py\` | \`actor_user_id\` and \`resolver_user_id\` are UUID; operation, organization, outbox and lease IDs are UUID |
| \`tools/approvals.py\` | \`requester_id\` and \`approver_id\` are UUID |
| \`billing/service.py\` | Billing usage/ledger record IDs and organization IDs are UUID; these are not user identities |
| \`chat/auth.py\` | Firebase UID is already a string; temporary membership resolver is environment-backed |

## 4. RLS and PostgREST boundary

A Firebase ID token is not automatically a Supabase access token. Existing SQL policies and functions call \`auth.uid()\`, and the current identity provider authenticates against Supabase Auth.

Therefore, changing database columns to TEXT alone is insufficient. Before implementing Option A, the architecture must specify how a verified Firebase UID becomes a trusted database authorization context. The chosen approach must ensure:

- The client cannot forge the Firebase UID, organization ID or role.
- Database membership and role changes take effect without redeploying an environment allow-list.
- Tenant-scoped queries and RPCs enforce the verified identity.
- Service-role credentials remain server-only.
- RLS behavior is tested under the actual identity context; tests must not merely run as a table owner or service role.
- Account deletion, worker execution, durable-run resume and operation resolution preserve the same canonical actor identity.

No custom JWT signing scheme, Firebase-to-Supabase identity link, or service-role-only data-access redesign is selected by this inventory.

## 5. Required sequence before production membership resolution

1. Preserve the recorded target of Firebase UID TEXT as the canonical application user key unless an explicit architecture decision supersedes it.
2. Decide and document the PostgREST/RLS trust boundary for Firebase-authenticated requests.
3. Recover the seven authoritative historical baseline migrations or an approved schema-only source. The strict baseline gate currently remains \`NOT READY\`.
4. Build a complete relation, FK, unique-key, trigger, RLS, helper-function and RPC dependency matrix from authoritative DDL.
5. Convert only user identity columns and actor parameters to TEXT; keep UUID resource identifiers unchanged.
6. Update Supabase identity, chat membership, conversation, approval, operation, durable-run and account-deletion adapters consistently.
7. Add tests for Firebase UID revocation, organization removal, role changes, cross-tenant access, actor binding, account deletion and worker recovery.
8. Run fresh PostgreSQL 17 installation, ordered feature replay, RLS tests and effective ACL tests in disposable CI.
9. Only after all gates pass, replace \`EnvironmentMembershipStub\` with the authoritative database-backed membership resolver.

## Gate

**Phase 225: impact inventory recorded; production identity conversion remains blocked.**

Do not cast Firebase UID strings to UUID, create an unreviewed mapping table, change the canonical database, or claim Firebase chat is production tenant-authenticated.
