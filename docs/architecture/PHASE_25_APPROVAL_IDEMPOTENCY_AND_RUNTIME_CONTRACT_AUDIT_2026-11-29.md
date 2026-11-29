# Phase 25 — Approval, Idempotency and Runtime Contract Audit
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope and safety
Read-only inspection of the FastAPI Supabase execution persistence adapter, ToolDispatcher, approval endpoints, approval/idempotency SQL migrations, and related tests. No source, SQL, database, workflow, or production state was changed.

## 1. Runtime adapter requires the final migration signatures
The checked-in `SupabaseExecutionPersistence` adapter expects `reserve_execution_idempotency` to return `lease_token`, and calls `complete_execution_idempotency` with `p_lease_token`. Those contracts are introduced by migration `20261126220000_dang_idempotency_lease_fencing.sql`; the initial migration `20261126180000` does not return a fencing token and exposes a five-argument completion RPC without it.
The same adapter sends `p_workflow_id` to `record_agent_run_step`, requiring the 13-argument function from `20261126233000_dang_run_step_workflow_reference.sql`. The earlier `20261126230000` migration defines only the 12-argument signature.
Therefore the subset currently used by CI (180000 + 230000 + 240000 + 28180000) is not sufficient to support the current Python adapter contract. A test of only this subset cannot establish runtime compatibility. The complete ordered migration chain must be replayed and the final function signatures asserted before any application.

## 2. Approval creation and decision trust boundary
`ToolDispatcher` derives requester, organization, tool, version, canonical payload fingerprint, and execution snapshot from `TrustedExecutionContext` and the server-side tool registry. It passes those values to the service-role-only `create_approval_request` RPC. The authenticated approval decision RPC derives the approver exclusively from `auth.uid()`, checks owner/admin/manager role, rejects self-approval, locks the row, checks pending state and expiry, and records the decision. This separation is sound in principle and should remain canonical.
`get_approved_approval_execution_snapshot` returns the exact stored snapshot only when organization, approval ID, requester, tool/version, fingerprint, approved status, expiry, and distinct approver match. FastAPI then compares the snapshot to the original request before dispatch. Preserve this exact-snapshot binding.

## 3. Approval requester read policy needs membership review
The initial migration's `approval_requests_select_own_or_manager` RLS policy allows a requester to select a row whenever `requester_id = auth.uid()`, without also requiring active membership in that row's organization. A user removed or suspended from an organization may therefore continue reading their own approval request metadata while their membership is inactive. Manager reads are gated through `private.has_org_role`, but requester self-read is not.
Recommended forward-only policy correction: require both requester identity and active organization membership for requester self-read, while preserving the manager role path. Add a test for a requester whose membership is removed after request creation. Do not edit the historical migration in place; propose a separate additive/forward-only migration after confirming the exact `private.is_org_member` / membership-status semantics in the canonical baseline.

## 4. Idempotency key scope and actor fingerprint behavior
`ToolDispatcher` fingerprints the canonical tuple containing tool ID, tool version, organization ID, authenticated actor user ID, and arguments. The SQL uniqueness constraint, however, is `(organization_id, idempotency_key)`, not `(organization_id, actor_user_id, idempotency_key)`. Reusing the same key from another actor in the same organization therefore finds the first actor's record and returns `conflict` because the actor-bound fingerprint differs; it does not create an independent reservation.
This is fail-closed and prevents cross-actor replay, but it is a stricter organization-wide key namespace than an actor-scoped namespace. Preserve current behavior until product semantics are explicitly selected. If actor-scoped keys are required, design a forward-only schema/RPC transition and concurrency tests; do not silently alter the unique key.

## 5. Existing tests are primarily adapter/unit tests, not SQL contract proof
Python tests verify that the adapter sends lease tokens and that the dispatcher rejects conflicts, in-progress reservations, stale completion, and approval snapshot mismatch. These tests use mock HTTP transports or fake persistence and do not execute the SQL RPC bodies.
The SQL lease test covers a 12-argument run-step function in the currently selected CI subset. There is no demonstrated SQL test covering the final 13-argument workflow-aware signature, approval inbox/decision RLS, immutable approved snapshot behavior, or concurrent idempotency reservation after lease-token migration.

## 6. Required next test set
1. Replay all ten execution migrations in timestamp order plus the later lease-fencing migration in a disposable PostgreSQL environment.
2. Assert exactly the intended `pg_proc` signatures and `proacl` grants for all adapter RPCs; specifically assert 6-argument `complete_execution_idempotency` with lease token and 13-argument `record_agent_run_step` with workflow ID.
3. Test approval requester read before and after membership removal, manager inbox scope, self-approval rejection, cross-tenant approval lookup, expired approval, and exact snapshot mismatch.
4. Test same actor/same key/same payload replay; same actor/same key/different payload conflict; different actor/same org/same key current conflict behavior; different organization/same key isolation; concurrent reservation; lease reclaim token rotation; stale-token completion rejection.
5. Keep all tests on disposable databases. No canonical migrations, registry seed rows, n8n activation, or production dispatch until the full chain and positive authenticated E2E pass.

## Evidence limits
This is a source-contract audit. It does not claim that any SQL has been replayed or that approval/idempotency functions work on the live canonical project. The live canonical database still lacks the execution-persistence tables/RPCs at this snapshot.