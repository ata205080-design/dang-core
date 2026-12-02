# Phase 221-B — RLS Policy and Function Security Review (Reference-Only)

Date: 2026-12-02  
Repository: `ata205080-design/dang-core`  
Branch: `feature/backend-architecture-alignment`  
Parent: `2a15958311e02b9fafa64a84f2b7da5477be0496`

## Scope and evidence boundary

This review mechanically inspected the SQL text of `supabase/reconstructed_baseline/catalog_candidate_2026-11-28.sql`. That artifact is an explicitly non-authoritative catalog snapshot. The findings below are therefore candidate-contract observations and review questions, not assertions about the canonical database's current effective security. No live database catalog was queried.

The snapshot contains 48 permissive policies over 14 public tables, eight function definitions and 11 triggers.

## Policy inventory

| Table | Policies | Candidate access shape |
|---|---:|---|
| agent_runs | 1 | SELECT by run owner or owner/admin/manager |
| agents | 4 | Member SELECT; owner/admin/manager mutations |
| audit_events | 1 | Owner/admin/manager SELECT only |
| conversations | 4 | CRUD scoped to authenticated user; org membership required when tenant-bound |
| departments | 4 | Member SELECT; owner/admin/manager mutations |
| knowledge_chunks | 4 | Member SELECT; owner/admin/manager/operator mutations |
| knowledge_documents | 4 | Member SELECT; owner/admin/manager/operator mutations |
| messages | 4 | CRUD scoped to authenticated user and parent conversation |
| organization_members | 4 | Self/admin/manager SELECT; owner/admin membership management with owner-row restrictions |
| organizations | 2 | Member SELECT; owner/admin UPDATE |
| profiles | 4 | Authenticated user can CRUD own profile |
| tool_registry | 4 | Member SELECT; owner/admin mutations |
| user_settings | 4 | Authenticated user can CRUD own settings |
| workflow_registry | 4 | Member SELECT; owner/admin mutations |

All policies in the candidate are PERMISSIVE and target the authenticated role. PostgreSQL combines permissive policies with OR semantics for a given command. The final contract must therefore review the complete policy set per table/command, not approve each policy in isolation.

## Positive design signals (not yet validated)

1. Tenant-bound agent, department, knowledge, tool and workflow records call membership/role helper functions with the row's organization identifier.
2. Conversation and message policies bind rows to `auth.uid()`; message checks also validate the parent conversation and its tenant membership.
3. Knowledge chunk policies include the operator role for write operations, consistent with ingestion workflows, while retrieval remains member-scoped.
4. Organization membership INSERT/UPDATE policies reject rows whose resulting role is `owner`; UPDATE/DELETE policies also exclude existing owner rows.
5. The candidate membership trigger rejects changes to a membership's organization_id or user_id.
6. Audit events have a SELECT policy only in this candidate, consistent with a server-controlled append path rather than direct authenticated writes.

## Security gaps and decisions still required

### A. Function EXECUTE privilege exposure

The candidate contains zero REVOKE statements. It grants EXECUTE on selected helper/RPC functions to authenticated and/or service_role, but does not show revocation from PostgreSQL's default PUBLIC EXECUTE privilege.

Required contract:
- Explicitly revoke EXECUTE from PUBLIC for every application function unless public invocation is intentionally required and reviewed.
- Grant EXECUTE only to the narrow roles that call each function.
- Test effective privileges with `has_function_privilege` for PUBLIC, anon, authenticated, service_role and the actual function owner.
- Treat trigger functions separately; trigger invocation semantics and direct invocation permissions must both be reviewed.

This is a candidate SQL hardening issue, not proof of the live database's current grants.

### B. Function ownership is only partially declared

The candidate explicitly assigns owners to four private functions, but does not declare owners for `public.create_organization`, `public.search_knowledge_chunks`, `public.set_org_updated_at`, or `public.set_updated_at`.

Required contract: every function must have an explicit expected owner, language, volatility, SECURITY DEFINER/INVOKER posture, fixed search_path, and EXECUTE grant matrix. SECURITY DEFINER owners must be reviewed for RLS bypass and object ownership implications.

### C. SECURITY DEFINER helper behavior

The candidate defines `private.has_org_role`, `private.is_org_member`, and `public.create_organization` as SECURITY DEFINER with fixed search_path values. The first two use `auth.uid()` and active membership checks; create_organization checks authentication and creates the initial owner membership.

Before approval:
- Confirm the function owner is a trusted non-login/platform owner with only required privileges.
- Confirm all object references are schema-qualified where appropriate.
- Test null auth.uid(), inactive membership, cross-tenant probes, role escalation attempts and malformed organization inputs.
- Confirm no unsafe dynamic SQL or caller-controlled search_path behavior.
- Verify EXECUTE is not inherited by PUBLIC/anon unintentionally.

### D. Membership governance

The candidate blocks direct creation of owner membership rows and prevents updating/deleting an existing owner row through these policies. The identity trigger prevents changing organization_id/user_id. However, the candidate does not demonstrate a last-owner invariant or a controlled owner-transfer workflow.

Required contract: define and test how an organization can retain at least one active owner, how owner transfer is authorized, and how account deletion or suspension affects the final owner. A simple row policy is not enough to prove the invariant under concurrent transactions.

### E. User-only conversation visibility

Conversation/message policies are user-scoped even for organization-bound conversations. That may be a deliberate privacy boundary. The product contract must explicitly decide whether tenant admins/managers can read employee conversations, and ensure the UI and backend use the same rule. Do not silently widen access based on administrative role.

### F. Audit event writes

The candidate has no authenticated INSERT policy for audit_events. This supports a server-controlled writer model, but requires a defined append RPC/service-role path, tenant identity validation, redaction rules, and proof that application roles cannot UPDATE/DELETE/TRUNCATE. The snapshot alone omits table grants, so effective mutation denial cannot be inferred.

### G. Role vocabulary and authorization parity

Candidate policies use owner/admin/manager/operator/viewer-style membership roles, but not every role appears in every mutation rule. Reconcile this with Python authorization checks, tool required_roles, approvals, and service-side operations. Build positive and negative tests for every table/command/role pair.

## Trigger inventory

The 11 candidate triggers comprise:
- updated_at maintenance on agents, conversations, departments, knowledge_documents, organizations, profiles, tool_registry, user_settings and workflow_registry;
- immutable membership identity on organization_members;
- profile creation after auth.users INSERT.

The final contract must record trigger timing/event, attached table, function, function owner, SECURITY DEFINER status, search_path, and whether the trigger's side effects execute under a privileged context. The auth.users trigger depends on Supabase-managed Auth objects and must be represented as a platform prerequisite, not recreated as application-owned Auth schema.

## Required tests before approval

1. RLS matrix tests for every table and SELECT/INSERT/UPDATE/DELETE command.
2. Cross-tenant read/write denial, including attempts to change organization_id during UPDATE.
3. Inactive-member and removed-member denial.
4. Owner/admin/manager/operator/viewer positive and negative role matrix.
5. Membership owner-transfer and concurrent last-owner protection tests.
6. Conversation privacy tests for user versus tenant admin/manager.
7. Audit append-only and redaction tests under actual runtime roles.
8. Function EXECUTE privilege tests including PUBLIC and anon.
9. SECURITY DEFINER owner, search_path and RLS-bypass behavior tests.
10. Trigger behavior tests, including auth user creation and membership identity immutability.

## Gate

**Phase 221-B: reference policy/function/trigger review recorded. Authoritative security contract remains open.**

This review does not certify canonical Supabase, does not authorize use of the candidate as baseline SQL, and does not close the column/FK/index/grant/Storage or full Python-consumer inventories. No SQL was executed and no database, migration, production data, deployment, merge, or worker state was changed.
