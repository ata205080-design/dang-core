# Phase 209 — Account Deletion Data Coverage and Runtime Readiness Audit

Date: 2026-12-01  
Audited branch: `feature/backend-architecture-alignment`  
Audited source head: `2c9164adfbc4dfc5e5fff79bf88889e4a91c0e77`  
Scope: seven account-deletion migrations, six SQL contract tests, Python privacy API/worker/queue/adapters/finalizer/factory, application lifespan, and Render/Celery runtime configuration. No code, SQL, database, or runtime settings were changed in this audit.

## 1. Executive result

The account-deletion subsystem has a careful inventory-first executor, database preflight, service-role-only lease RPCs, fenced heartbeat/retry, per-resource verification, and a recoverable two-phase Supabase Auth finalizer. It is intentionally disabled by default.

**The subsystem is not safe to activate yet.** The source audit found identity foreign-key blockers and missing personal-data coverage that can cause deletion to fail after partial data mutation or leave sensitive execution snapshots behind. Separately, no production worker runtime is wired, so accepted requests do not currently have an active in-process executor in the API service.

## 2. Exact sources inspected

Migrations:
1. `20261127170000_dang_account_deletion_requests.sql`
2. `20261127180000_dang_account_deletion_write_guard.sql`
3. `20261128100000_dang_account_deletion_worker_leases.sql`
4. `20261128110000_dang_account_deletion_lease_lifecycle.sql`
5. `20261128120000_dang_account_deletion_identity_finalization.sql`
6. `20261128130000_dang_account_deletion_preflight.sql`
7. `20261128140000_dang_account_deletion_resource_adapters.sql`

SQL tests:
- `supabase/tests/account_deletion_requests.sql`
- `supabase/tests/account_deletion_worker_leases.sql`
- `supabase/tests/account_deletion_lease_lifecycle.sql`
- `supabase/tests/account_deletion_identity_finalization.sql`
- `supabase/tests/account_deletion_preflight.sql`
- `supabase/tests/account_deletion_resource_adapters.sql`

Python/runtime sources:
- `apps/api/src/dang/privacy/api.py`
- `apps/api/src/dang/privacy/worker.py`
- `apps/api/src/dang/privacy/runner.py`
- `apps/api/src/dang/privacy/queue.py`
- `apps/api/src/dang/privacy/adapters.py`
- `apps/api/src/dang/privacy/finalizer.py`
- `apps/api/src/dang/privacy/factory.py`
- `apps/api/src/dang/privacy/manifest.py`
- `apps/api/src/dang/app.py`
- `apps/api/src/dang/lifespan.py`
- `render.yaml`
- `apps/api/src/dang/workers/celery.py`
- `apps/api/src/dang/workers/celery_app.py`

## 3. Critical identity foreign-key gap

The current user-deletion manifest contains ten resource groups:
`profile`, `user_settings`, `personal_conversations`,
`organization_memberships`, `organization_ownership`,
`organization_conversations`, `storage_ownership`,
`agent_run_attribution`, `audit_actor_attribution`, and
`tenant_creator_attribution`.

It does not include these identity references:

- `approval_requests.requester_id` references `auth.users(id) ON DELETE RESTRICT`.
- `approval_requests.approver_id` references `auth.users(id) ON DELETE RESTRICT`.
- `agent_operations.actor_user_id` references `auth.users(id) ON DELETE RESTRICT`.

The account-deletion preflight and resource inventory do not inspect or resolve
these references. The Python finalizer calls Supabase Auth Admin deletion only
after the resource adapters have run. If any of these rows reference the user,
Auth deletion can fail at the end of the sequence, after earlier profile,
membership, conversation, or attribution mutations have already occurred.
The request can then be retried and eventually sent to manual review, but the
user identity and restrictive references remain.

**Release blocker:** define and implement a deliberate retention/anonymization
policy for requester, approver, and operation actor identity before any
deletion worker can be enabled. Do not simply cascade-delete approval or
operation history.

## 4. Missing execution-data coverage

The current manifest does not include or otherwise document retention handling
for these tables and payloads:

- `agent_run_steps.input_snapshot` and `output_snapshot`;
- `approval_execution_payloads.execution_snapshot`;
- `agent_operations.payload` and `result`;
- `agent_outbox.payload`;
- `execution_idempotency.response`.

These fields can contain tool arguments, user-provided text, execution results,
or other personal data. Existing account-deletion resource adapters cover
`agent_runs` attribution, but do not scrub the associated run-step snapshots
or the listed operation/approval/idempotency payloads.

The `agent_run_attribution` adapter nulls `agent_runs.user_id` and redacts
run summaries/metadata. If run-step snapshot cleanup is added, its execution
must occur before that mutation removes the user-to-run relationship, or the
worker must persist a verified run-ID inventory before changing attribution.
The current worker sorts resource keys alphabetically, so a safe dependency
order must be explicit rather than assumed.

**Release blocker:** expand the data inventory and specify, per resource,
delete/anonymize/retain/block disposition, retention basis, identity lookup,
idempotency, verification, and ordering. Add tests for every sensitive payload
and restrictive foreign key.

## 5. Existing safety controls that are aligned

- User requests are created through an authenticated SECURITY DEFINER RPC;
  direct authenticated table INSERT/UPDATE/DELETE was revoked.
- Claim, heartbeat, retry, manual-review, preflight, inventory, mutation,
  verification, and finalization RPCs are granted to service_role only.
- Claim uses `FOR UPDATE SKIP LOCKED`, a fresh lease token, bounded attempts,
  and an expiring lease.
- The Python executor requires exact resource-manifest coverage, performs
  preflight and complete inventory before mutation, heartbeats around bounded
  steps, verifies each resource, and stops on lease loss.
- The finalizer records the start marker under the active lease, calls Auth
  Admin, and leaves a recoverable state if Auth deletion succeeds but request
  completion does not.
- Storage ownership uncertainty and organization ownership/conversation
  handoff are fail-closed blockers. The global unowned-Storage-object check is
  conservative and may block unrelated users until ownership is reconciled.

These controls do not compensate for missing resource coverage or the
restrictive identity references above.

## 6. Runtime activation status

- `build_account_deletion_executor` defaults `execution_enabled=False`.
- `tests/test_account_deletion_factory.py` verifies that the composed executor
  is disabled by default and makes no database/Auth Admin calls.
- `apps/api/src/dang/app.py` does not construct or inject the account-deletion
  executor or runner.
- `apps/api/src/dang/lifespan.py` starts only the explicitly supplied
  operation and knowledge schedulers; it does not start the privacy runner.
- `render.yaml` defines only the API web service and no account-deletion
  worker service.
- The Celery app is a generic disabled worker shell and has no account-deletion
  task registration/autodiscovery path.

Therefore the API can accept and report an account-deletion request, but this
repository configuration does not currently run the deletion executor. This
is a safe disabled state, not a completed production deletion workflow.

Do not activate a worker or add destructive scheduling until the foreign-key
and data-coverage blockers have been resolved, PostgreSQL 17 tests cover the
expanded resource map, and an explicit production approval is obtained.

## 7. Migration inventory correction

A fresh listing of `supabase/migrations/` returned **46 timestamped SQL
files** on the audited branch, including the Phase 208 billing hardening
migration. The earlier Phase 208 report's count of 47 was an arithmetic
overcount and is corrected to 46. With seven missing authoritative baseline
sources, the complete source reconstruction requirement is **53 files**.

## 8. Outcome and next sequence

- Account-deletion SQL and Python control flow: **audited**.
- Restrictive Auth foreign-key references: **confirmed blocker**.
- Sensitive execution/approval/outbox/idempotency payload coverage: **incomplete**.
- Worker runtime integration: **not wired; safely disabled**.
- Canonical Supabase or production changes: **none**.

Next order:
1. Design retention/anonymization for approval requester/approver and operation actor identities.
2. Extend the deletion manifest and SQL adapters to cover sensitive execution, approval, outbox, and idempotency payloads with dependency ordering.
3. Add disposable PostgreSQL tests proving all user-linked restrictive FKs are resolved before Auth deletion and all sensitive payloads are either redacted or retained under an explicit policy.
4. Wire a dedicated Python worker only after the above gates; keep it disabled until the user explicitly authorizes production activation.
5. Continue preserving the seven missing baseline SQL sources as a hard release blocker.

PR #7 remains open, Draft, unmerged, and based on
`feature/dang-core-google-audio-integration`.
