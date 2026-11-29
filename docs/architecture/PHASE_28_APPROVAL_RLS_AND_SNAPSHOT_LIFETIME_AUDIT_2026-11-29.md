# Phase 28 — Approval RLS and Snapshot Lifetime Audit
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope and safety
Read-only inspection of the exact execution/approval migration sources on the safe integration branch. This phase adds an audit document only. No SQL, application code, Supabase project, n8n workflow, Cloudflare Worker, CI run, or production setting was changed.

## 1. Approval requester RLS can outlive organization membership
In `20261126180000_dang_tool_execution_persistence.sql`, policy `approval_requests_select_own_or_manager` allows a row when `requester_id = auth.uid()` OR `private.has_org_role(...)`. The requester branch does not independently require active membership in the row's organization.
Consequently, a user whose organization membership is later revoked may still satisfy the requester branch and read their historical approval request rows, subject to other platform-level controls. This is a tenant-membership revocation gap.
Required forward-only correction proposal: make requester visibility conditional on active membership in the same organization, using the canonical membership helper/policy contract; retain the manager branch. Add SQL tests for active requester, revoked requester, active manager, unrelated tenant, and anonymous access. Do not edit the historical migration in place.

## 2. Approval execution snapshot has a lifetime coupling that needs an explicit decision
In `20261126210000_dang_private_approval_execution_payloads.sql`, `get_approved_approval_execution_snapshot` requires both `approval.status = 'approved'` and `approval.expires_at > now()`.
The decision RPC only accepts approval before expiry, but the snapshot read also becomes impossible after expiry even when the approval was validly approved before its deadline. This may be intentional if expiry is meant to bound execution as well as decision time; otherwise it can strand approved operations after a queue delay.
Required decision: define whether `expires_at` is a decision deadline only or an execution authorization deadline. Add tests for approval immediately before expiry, snapshot retrieval after expiry, and explicit cancellation/revocation semantics. Do not weaken expiry checks without product/security approval.

## 3. Existing protections confirmed in source
- `decide_approval_request` derives actor from `auth.uid()`, requires manager/owner/admin role, and rejects self-approval.
- Approval execution payloads are stored in a separate RLS-enabled table with all access revoked from public/anon/authenticated and granted only to service_role.
- Snapshot retrieval binds organization, approval ID, requester, tool key/version, fingerprint, approved status, and distinct approver/requester.
- Approval creation and snapshot writes are service_role-only; the API must derive requester identity from verified authentication and must not accept a caller-supplied actor identity as trusted.

## 4. Additional integration gate
The SQL sources are available but source presence does not prove runtime behavior. Before staging integration, test:
1. membership revocation immediately before requester SELECT;
2. requester and approver roles across two organizations;
3. self-approval and expired approval rejection;
4. snapshot immutability/consistency for repeated idempotent create requests;
5. approval accepted before expiry but continuation delayed until after expiry;
6. service-role boundary and exact RPC signatures/grants.

## Evidence limits
This is a source-level security review. No disposable PostgreSQL execution was performed, no tests were run, and no live Supabase policy or RPC was modified. The seven original canonical baseline migration SQL bodies remain unrecovered; the generated schema candidate remains test-only and is not historical provenance.
