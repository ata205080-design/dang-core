# Phase 179 — Operations, Outbox, and Recovery Safety Audit

Date: 2026-12-08
Branch: `feat/dang-durable-runtime-wiring`
Pull request: #33 (Draft; not merged)

## API identity and privileged RPC boundary

- User-facing operation acceptance and resolution first authenticate the Supabase bearer token and verify active membership in the requested organization.
- The API constructs the actor context from the verified identity; it does not trust a role or user ID supplied in the request body.
- Acceptance and worker RPCs are service-role-only. The service-role client remains server-side; the browser receives only the normal API response.
- Unknown-outcome resolution is exposed only after the API verifies the caller is an active owner/admin/manager. The server passes the verified identity's user ID to the service-role RPC, and SQL independently checks active membership and manager role before writing the resolution.
- Operation status is a separate authenticated SQL function deriving the actor from `auth.uid()`; actors can read their own operations, while active owners/admins/managers can read organization operations.

## Transactional outbox and lease integrity

- Operation and outbox tables have RLS enabled and direct table grants revoked from public, anon, authenticated, and service_role.
- Privileged mutation occurs through narrowly granted `SECURITY DEFINER` RPCs with an empty search path. Worker/accept/complete/resolve RPCs are service-role-only; the user-facing status RPC is authenticated-only.
- Acceptance writes the operation and outbox event transactionally. Idempotency is scoped by organization, actor, operation type, and idempotency key; request fingerprints reject reuse with different input.
- Outbox claims use row locking with `SKIP LOCKED`, lease tokens, worker IDs, bounded lease duration, and attempt limits.
- Operation claims bind organization, operation ID, worker ID, lease token, and monotonically increasing lease generation. Lease renewal and completion require the exact active fence.
- Worker validates every returned lease against the original relational outbox event before invoking the handler.

## Side-effect and retry safety

- The worker runs a heartbeat while the handler executes. Lease loss, heartbeat failure, handler exception, invalid result, or sensitive result fields are quarantined as `unknown_outcome` rather than blindly retried.
- A timeout/cancellation after dispatch is treated as an uncertain external side effect, not proof that the action did not happen.
- Retryable failures are retried only when the handler explicitly returns that status and a bounded retry delay. Terminal outcomes are acknowledged only after the database accepts the exact lease-fenced completion.
- Expired running operations are reconciled to `unknown_outcome`, not re-executed automatically.
- Recovery code requires a verified external effect outcome or human review; the unverified observer remains fail-closed.

## Audit trail

Manual unknown-outcome resolution writes an `audit_events` row with organization, verified resolver, target operation, outcome, resolution, and reason. Sensitive result keys are rejected before persistence.

## Findings

No confirmed tenant-boundary or lease-fencing bypass was identified in the reviewed operation path. The current behavior intentionally prefers quarantining an uncertain external side effect over automatic duplicate execution.

This is a repository and migration-source review. It does not certify the live database migration state or prove that production workers are configured with the intended secrets and network controls.

## Evidence reviewed

- `apps/api/src/dang/api/v1/operations.py`
- `apps/api/src/dang/tools/operation_ledger.py`
- `apps/api/src/dang/tools/operation_worker.py`
- `apps/api/src/dang/tools/operation_handler.py`
- `apps/api/src/dang/tools/operation_scheduler.py`
- `apps/api/src/dang/tools/recovery.py`
- `apps/api/src/dang/tools/recovery_batch.py`
- `apps/api/src/dang/tools/recovery_verifiers.py`
- `supabase/migrations/20261129100000_dang_operation_ledger_transactional_outbox.sql`
- `supabase/migrations/20261129110000_dang_operation_status_read_api.sql`
- Related operation acceptance, worker, lease, retry, unknown-outcome, and recovery regression tests.

## Safety

No production worker was activated, no live database was mutated, no secret was changed, no deployment occurred, and no merge was performed.
