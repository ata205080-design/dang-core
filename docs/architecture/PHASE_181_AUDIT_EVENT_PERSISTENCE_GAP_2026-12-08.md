# Phase 181 — Audit Event Persistence Coverage Gap

Date: 2026-12-08
Branch: `feat/dang-durable-runtime-wiring`
Pull request: #33 (Draft; not merged)

## Existing implementation

- The database already has `public.audit_events` with organization, actor, event type, target, outcome, trace ID, JSON details, and timestamp.
- RLS is enabled. Authenticated read access is limited to active owner/admin/manager roles through the organization role policy.
- Authenticated users receive read-only access to the table; direct authenticated insert/update/delete is not granted.
- Trusted server-side components use the service role for writes. The operation unknown-outcome resolution SQL function writes a durable audit event after the verified manager resolution.
- Other existing components emit operational/harness logs and workflow state, but there is no dedicated `dang.audit` package or common audit-writer contract in the current source tree.

## Gap

The current database table is a valid foundation, but it is not yet a unified audit subsystem. In particular, the reviewed branch does not expose a common server-side contract that consistently records:
- agent run accepted/completed/rejected/failed outcomes;
- prompt-security blocks and classifier outages;
- tool dispatch and approval request/decision outcomes;
- organization-scoped configuration or permission changes;
- billing lifecycle and account-deletion administrative actions.

This does not mean the underlying controls are absent. It means their audit events are not yet routed through one consistent durable writer with common redaction, event naming, trace correlation, and failure policy.

## Safe implementation plan

1. Define a typed, allowlisted audit event contract (no arbitrary raw prompt, tool payload, credential, or provider response storage).
2. Add a single writer to the shared FastAPI runtime, using the existing `audit_events` table and service-role boundary.
3. Add a narrowly granted server-only persistence function or a bounded insert method; do not grant authenticated clients direct write access.
4. Redact secrets and enforce event/detail size limits before persistence.
5. Define which audit writes are best-effort telemetry and which are mandatory security/accountability records. Mandatory audit failure must fail closed for the associated privileged action; it must not silently proceed.
6. Integrate in small steps with Agent Core, approvals, tool execution, Billing, and Privacy, retaining existing event sources and schema compatibility.
7. Add SQL/RLS, redaction, idempotency, trace-correlation, and failure-policy tests before enabling the writer.

## Subsequent progress

The initial gap recorded here was partially addressed in Phase 183: a shared audit writer, append-only service-role persistence boundary, mandatory prompt-security events, Agent run outcome events, and transactional approval-decision events are now implemented. The remaining coverage gaps are listed in the Phase 183 record.

## Decision at the time of this audit

Do not create empty target files or a decorative package just to match `map.plan`. The unified audit subsystem is a genuine remaining capability and should be implemented as a connected runtime service in a separate, test-backed phase. No migration or source implementation was added in this audit phase.

## Evidence reviewed

- `supabase/migrations/20261126150525_dang_multitenant_core_v1.sql`
- `supabase/migrations/20261126150925_dang_rls_tenant_scoping_and_rag_v1.sql`
- `supabase/migrations/20261129100000_dang_operation_ledger_transactional_outbox.sql`
- `apps/api/src/dang/core/harness_runtime.py`
- `apps/api/src/dang/core/runtime_factory.py`
- `apps/api/src/dang/tools/operation_ledger.py`
- `apps/api/src/dang/api/v1/operations.py`

## Safety

No database schema, grants, RLS policy, audit event data, secret, worker, deployment, or merge was changed.
