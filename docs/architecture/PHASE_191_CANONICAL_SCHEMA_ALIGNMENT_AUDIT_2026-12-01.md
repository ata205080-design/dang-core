# Phase 191 — Canonical Schema Alignment and Read-only Security Gap Audit

Date: 2026-12-01
Project: canonical DANG Supabase project `xxcofgrqofonjqrckkze`
Database: PostgreSQL 17.11
Repository head reviewed: `3517545a2f8f1aa8ecdf3b2db6788bcd565addfa`
Status: Read-only audit; findings are not remediated.

## 1. Scope and safety

Read-only Supabase project metadata, migration ledger, public table metadata, PostgreSQL policy/grant catalogs, and selected source files were inspected. No SQL DDL/DML, migration, credential operation, deployment, or application runtime change was performed.

The review is bounded to the returned public-schema inventory, catalog query results, and the named source files. It is not a full database security certification or exhaustive repository search.

## 2. Canonical project and migration ledger

- Project reference: `xxcofgrqofonjqrckkze` (the canonical DANG project).
- Project status returned: `ACTIVE_HEALTHY`.
- PostgreSQL version returned: `17.11.0.019`.
- The live migration ledger contains exactly the seven baseline version/name pairs recorded in `docs/database/baseline-migrations.json`.
- The seven corresponding historical SQL files are still absent from the repository migration directory according to the existing source-recovery record.

Important distinction: the live migration ledger proves that those versions are recorded as applied; it does not recover the exact SQL source. The repository's strict checker verifies tracked file presence and basic inventory markers, not historical provenance or byte-for-byte authenticity. Do not treat ledger equality or a passing presence check as proof of source recovery.

Release gate remains: recover exact originals from the original workspace or verified backup, establish provenance, then replay the complete ordered chain on disposable PostgreSQL 17.

## 3. Python-native architecture versus legacy workflow schema

### Observed database residue

The live `public.workflow_registry` table includes:
- `n8n_workflow_id`
- a table comment describing an organization-approved n8n workflow allowlist
- related generic workflow registry fields

The live table currently contains zero rows; `n8n_workflow_id` is populated on zero rows.

### Source paths reviewed

- `apps/api/src/dang/tools/supabase_registry.py`
- `apps/api/src/dang/core/runtime_factory.py`
- `apps/api/src/dang/tools/operation_scheduler.py`
- `apps/api/src/dang/tools/registry.py`

In the reviewed source:
- `SupabaseToolRegistry` reads `tool_registry`; it does not query `workflow_registry`.
- The constructed `ToolDefinition` sets `workflow_id=None`.
- The reviewed runtime factory and operation scheduler do not contain n8n references.

This supports classifying the live n8n column/comment as legacy schema residue, not evidence that an n8n runtime is currently wired through these reviewed paths. This is not an exhaustive whole-repository proof.

### Required disposition

- Do not add n8n/Make/Zapier adapters, dependencies, task routes, docs, or runtime paths.
- Do not drop or rename the legacy table/column in the canonical project now.
- After baseline source recovery, perform a complete branch-aware source/dependency scan and inspect all database consumers.
- Then prepare a separately reviewed cleanup migration on disposable PostgreSQL 17; preserve any required compatibility contract and verify no clients or deployed versions consume the fields before removal.
- The desired end state is Python-owned workflow orchestration with PostgreSQL durable state and Celery/Redis transport, not an external low-code workflow registry.

## 4. Audit event hardening gap

The live `public.audit_events` table:
- has RLS enabled;
- has a SELECT policy limited to organization owner/admin/manager roles;
- has no UPDATE, DELETE, or ALL RLS policy in the inspected policy catalog;
- has no non-internal trigger attached in the inspected trigger catalog;
- has INSERT, SELECT, UPDATE, and DELETE table privileges granted to the `authenticated` role in the inspected grants view.

Interpretation:
- The lack of UPDATE/DELETE RLS policies currently denies ordinary authenticated-role mutation through RLS.
- However, the broad table-level UPDATE/DELETE grants remain unnecessary exposure, and there is no trigger-level mutation rejection as defense in depth.
- Therefore, the table's append-only intent is not fully hardened at the database privilege/trigger layer based on the inspected evidence.
- Do not call this table cryptographically immutable or absolutely immutable. Database owners and privileged roles remain trusted.

Required future hardening, only after baseline recovery:
1. Reconcile all grants and policies with the canonical historical SQL and current app write path.
2. Remove direct authenticated UPDATE/DELETE/TRUNCATE privileges where not required.
3. Restrict INSERT to a narrow server-side path after verifying the actual writer and service-role permissions.
4. Add a trigger rejecting UPDATE/DELETE for ordinary application roles as defense in depth, with a documented privileged maintenance procedure.
5. Add disposable PostgreSQL 17 tests for authenticated direct mutation denial, server append success, tenant scoping, and audit redaction.
6. Verify all audit writers and readers before changing privileges.

No privilege, policy, trigger, or table was modified during this audit.

## 5. RLS and tenant foundation observed

The inspected public tables had RLS enabled. Policies for organizations, memberships, departments, agents, knowledge documents/chunks, conversations/messages, tool registry, workflow registry, agent runs, and audit events use organization membership or role helper functions in the returned policy definitions.

This is evidence that a tenant/RBAC foundation exists; it does not prove complete tenant isolation. RLS bypass roles, service-role access paths, RPC security-definer behavior, all schemas, views, storage objects, and runtime negative tests still require separate verification.

## 6. Integration schema design reconciliation

The proposed tenant integration schema remains design-only. The inspected public schema did not show the proposed dedicated tables for:
- tenant integration connection lifecycle;
- encrypted credential envelope versions;
- OAuth grant lifecycle;
- webhook endpoint registrations;
- durable provider webhook inbox.

Do not infer that existing `tool_registry.secret_ref` or `workflow_registry.credential_ref` is a secure Credential Vault. Those fields are references only and do not establish encryption, key custody, rotation, or decrypt authorization.

## 7. Next implementation gates

1. Recover and provenance-check the seven original baseline SQL files.
2. Complete branch-aware repository and dependency scan for legacy workflow references.
3. Identify every current audit_events writer, reader, and service-role grant path.
4. Run disposable PostgreSQL 17 tests for current RLS, direct grants, audit mutation denial, and tenant cross-access.
5. Reconcile the proposed tenant integration tables against the actual schema and existing RPCs.
6. Select a KMS/Vault provider and Python cryptographic dependency.
7. Only then author feature migrations and Python integration lifecycle code in the working branch.
8. Obtain explicit approval before canonical migration, production activation, deploy, merge, or removal of legacy database objects.

## 8. Current decision

- Canonical DB is healthy and records the seven expected baseline versions.
- Exact baseline SQL recovery is still blocked.
- A legacy n8n-named workflow registry remains in the DB but is empty; reviewed current Python source does not consume it.
- Audit table RLS currently lacks mutation policies, but broad authenticated UPDATE/DELETE grants and absence of a mutation-rejection trigger are hardening gaps.
- Tenant integration CRUD, encrypted credential storage, OAuth, and provider webhook lifecycle are not established in the inspected schema.

This audit adds no runtime code, dependency, migration, schema change, production data change, deployment, or live credential.
