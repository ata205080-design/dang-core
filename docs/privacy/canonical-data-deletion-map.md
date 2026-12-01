# Canonical DANG data inventory and account-deletion policy

**Status:** read-only schema audit; policy proposal for implementation review. This document is not authorization to run migrations or delete data.

## Audit evidence

Canonical project: `xxcofgrqofonjqrckkze` (Frankfurt). The audit used the connected read-only Supabase account and PostgreSQL catalog queries. No writes, migrations, or row mutations were performed.

At audit time:

- 5 non-system schemas and 52 tables were reported by the Supabase inventory.
- `public` contains 14 application tables; all 14 reported estimated row counts of zero and RLS enabled.
- `auth` contains 27 managed tables; `storage` contains 10 managed tables; `private` has no tables; `supabase_migrations` has the migration ledger.
- The migration ledger contains exactly these 7 applied migrations:
  - `20261116100312 dang_initial_private_schema`
  - `20261116100324 dang_security_and_fk_index_hardening`
  - `20261116185828 dang_auto_create_profile_on_signup`
  - `20261126150525 dang_multitenant_core_v1`
  - `20261126150631 dang_rls_hardening_and_fk_delete_scope`
  - `20261126150925 dang_rls_tenant_scoping_and_rag_v1`
  - `20261126151030 dang_rls_policy_performance_and_fk_indexes`
- The repository's tracked `supabase/migrations` directory begins at `20261126180000` and does not contain source files for any of those seven applied migrations. The live database is therefore not reproducible from the tracked migration chain as currently checked out.
- The live `public` schema does **not** contain `account_deletion_requests`, any billing tables, or the other later feature tables represented by unapplied repository migrations. Do not infer that repository migrations have been applied just because CI tests them.

## Live application tables

| Table | Relevant observed ownership fields | Account deletion boundary |
|---|---|---|
| `public.profiles` | `id` | Delete the user's profile after dependent personal data is handled |
| `public.user_settings` | `user_id` | Delete user-scoped preferences/settings |
| `public.conversations` | `user_id`, nullable `organization_id`, nullable `agent_id` | Personal conversations may be deleted; organization conversations require handoff/retention review |
| `public.messages` | `conversation_id`, `user_id` | Delete only with an approved parent-conversation policy; preserve organization records until handoff is complete |
| `public.organization_members` | `organization_id`, `user_id`, `role`, `status` | Remove membership only after checking ownership and last-owner constraints |
| `public.organizations` | `created_by` | Tenant-owned business record; never delete solely because one member deletes their account |
| `public.departments` | `organization_id` | Tenant-owned; retain on user deletion |
| `public.agents` | `organization_id`, `created_by` | Tenant-owned configuration; retain and detach creator attribution where appropriate |
| `public.tool_registry` | `organization_id`, `secret_ref` | Tenant-owned integration registry; retain configuration, revoke/rotate user-bound credentials separately |
| `public.workflow_registry` | `organization_id`, `credential_ref` | Tenant-owned workflow configuration; retain and separately revoke user-bound credentials |
| `public.knowledge_documents` | `organization_id`, `created_by`, `source_uri` | Tenant-owned knowledge; retain for the organization, remove user-identifying attribution where lawful |
| `public.knowledge_chunks` | `organization_id`, `document_id` | Follows the tenant-owned document; do not delete on individual user deletion |
| `public.agent_runs` | `organization_id`, nullable `user_id` | Retain operational/usage evidence as required; anonymize user attribution rather than deleting tenant history |
| `public.audit_events` | `organization_id`, nullable `actor_user_id`, `details` | Retain security/audit evidence under an approved retention schedule; redact/anonymize actor PII |

Managed schemas also matter: `auth.users` and related Auth-managed identity rows must be handled only through the Supabase Auth Admin API, never by direct SQL deletion of internal Auth tables. `storage.objects` is a separate data domain; inventory actual buckets, object ownership metadata, and object paths before implementing any Storage adapter.

## Required preconditions and dispositions

### User-scoped data

- `profiles`: delete after user-owned records are reconciled.
- `user_settings`: delete.
- Personal conversations and messages: delete only when `organization_id IS NULL` and ownership can be proved from the live schema. Organization conversations require explicit retention/handoff policy; do not cascade-delete them merely because the creator is leaving.
- Memberships: remove only after an ownership preflight. If the user is the sole owner, return `block` and route to manual review until ownership is transferred or the organization is explicitly closed under a separate approved workflow.
- Identity: delete last through the Auth Admin API after all other domains verify. Never delete `auth.users` with raw SQL.

### Tenant-owned data

Organizations, departments, agents, tools, workflows, knowledge documents/chunks, organization conversations, and their Storage objects belong to the tenant, not to the individual who created them. Individual account deletion must not erase these assets. Where a creator/actor UUID is personal data, use a separately reviewed anonymization/detachment operation that preserves tenant integrity and auditability.

### Audit and retention

`audit_events` and `agent_runs` are not ordinary profile data. Preserve the minimum operational/security evidence required by law, contract, fraud prevention, and incident response. Remove or pseudonymize actor identity only after verifying that no unredacted PII remains in JSON `details`, request summaries, error fields, trace metadata, or logs. A non-empty retention basis must be recorded for every retained resource.

### Billing and deletion-request receipts

No billing tables or `account_deletion_requests` table were present in the live canonical `public` schema during this audit. The corresponding repository migrations are not evidence of deployment. Before billing migrations are approved and applied, extend this map to preserve immutable financial ledger/tax records while deleting or redacting user-bound payment tokens and account bindings according to the applicable retention rules. Keep a minimal deletion receipt with its user foreign key detached (`ON DELETE SET NULL`) only after the deletion-request migration is actually deployed and reviewed.

## Worker manifest requirements

The production adapter registry must be explicit and versioned. It must cover every user-scoped resource above, include a tenant-ownership preflight, include Auth Admin as the finalizer, and include a Storage inventory if any bucket contains user-owned content. An adapter omission must fail closed. Unknown tables, newly added user-reference columns, new buckets, or new external processors must block execution until added to the reviewed manifest.

The worker now supports a `block` inventory disposition. All resource inventories are collected before mutation; if any resource reports `block`, the executor stops before the first destructive step and routes the request to manual review. Use this for sole-owner organizations, unresolved organization conversations, missing object inventory, uncertain retention rules, and incomplete schema coverage.

## Migration reconciliation is a release blocker

1. Recover the exact source of the seven already-applied baseline migrations from trusted version control/backup history; do not reconstruct them from the current live schema.
2. Verify every recovered file byte-for-byte against the deployed schema and migration ledger in a disposable clone.
3. Build a forward-only migration plan for the unapplied feature migrations and test the complete chain on a disposable database.
4. Add an automated drift check comparing repository migration versions with the canonical ledger. The check must distinguish intentionally unapplied feature migrations from missing baseline source files.
5. Confirm backup/PITR and a tested restore before any canonical production migration.

## Release gates

- [ ] Baseline migration source recovered and verified.
- [ ] Full FK and trigger catalog reviewed, including cross-schema references and delete/update actions.
- [ ] Storage buckets, object ownership metadata, and object lifecycle verified.
- [ ] Sole-owner transfer/block workflow implemented and tested.
- [ ] Organization conversation handoff/retention decision approved.
- [ ] PII redaction tested across JSON fields, logs, traces, and provider copies.
- [ ] Billing migration state reconciled and financial retention policy approved.
- [ ] All manifest resources have real idempotent adapters and post-operation verification.
- [ ] Auth Admin finalizer is idempotent and recoverable after process interruption.
- [ ] Disposable database + isolated Storage integration tests pass.
- [ ] Production backup/restore and explicit release approval completed.


## Subsequent source-only recovery migration

The repository now contains `20261128120000_dang_account_deletion_identity_finalization.sql`, which adds a finalization marker and a service-role-only recovery path for the crash window after Auth identity removal. This migration is covered by disposable CI tests but is not present in the canonical project's applied migration ledger. Do not treat it as deployed.
## Verified FK actions and mandatory blockers (read-only catalog audit)

The canonical PostgreSQL catalog reports these relevant delete actions:

- `conversations.user_id -> auth.users.id ON DELETE CASCADE`.
- `messages.user_id -> auth.users.id ON DELETE CASCADE`.
- `messages(conversation_id, user_id) -> conversations(id, user_id) ON DELETE CASCADE`; this composite FK is **not deferrable**.
- `organization_members.user_id -> auth.users.id ON DELETE CASCADE`; the table also has `organization_members_identity_immutable` trigger.
- `organizations.created_by -> auth.users.id ON DELETE RESTRICT`.
- `agents.created_by`, `knowledge_documents.created_by`, `audit_events.actor_user_id`, and `agent_runs.user_id` use `ON DELETE SET NULL`.
- `profiles.id` and `user_settings.user_id` use `ON DELETE CASCADE`.

These facts change the deletion policy: deleting an Auth identity directly would cascade-delete every conversation and message owned by that user, including organization-scoped conversations. Since the composite message-owner FK is not deferrable, a safe handoff cannot be done by casually updating one side of the relationship. The worker must block account deletion while any organization-scoped conversation remains attached to the departing user, until a dedicated transactional handoff migration and tested procedure exists.

The worker must also block when the user is an organization's `created_by` value (the RESTRICT FK would reject Auth deletion) or is the only active `owner` member. A user who is one of multiple active owners is not blocked by the last-owner check, but any `created_by` reference still requires transfer. Membership rows themselves are removed by Auth deletion cascade; do not attempt to update their immutable user identity in place.

The Storage catalog currently contains the `storage.objects` and `storage.buckets` tables, but the canonical project returned **zero buckets**. The preflight still checks both `owner` and `owner_id` metadata and blocks if Storage ownership cannot be inventoried or user-owned objects exist. Zero buckets is an audit-time observation, not a permanent assumption.

The new source-only migration `20261128130000_dang_account_deletion_preflight.sql` implements `inspect_account_deletion_preconditions()` as a service-role-only, read-only JSON report. The worker calls it before resource inventory and mutation. This migration is covered by disposable CI tests and is not applied to the canonical database.


The code-level adapter registry is versioned in `apps/api/src/dang/privacy/manifest.py`. The executor refuses to start with a partial or unexpected adapter set; the Auth identity finalizer is separately pinned as `supabase_auth_admin`.


The source-only migration `20261128140000_dang_account_deletion_resource_adapters.sql` implements inventory/mutate/verify RPCs for all ten manifest keys. `apps/api/src/dang/privacy/adapters.py` and `factory.py` provide the concrete Supabase adapters and disabled-by-default composition. The SQL test exercises deletion, anonymization, idempotent replay, tenant preservation, and verification. None of these migrations have been applied to the canonical database.
