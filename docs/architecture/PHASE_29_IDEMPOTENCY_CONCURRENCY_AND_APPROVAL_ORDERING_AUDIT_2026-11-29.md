# Phase 29 — Idempotency Concurrency and Approval Ordering Audit
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope and safety
Read-only source review of:
- `supabase/migrations/20261126180000_dang_tool_execution_persistence.sql`
- `supabase/migrations/20261126220000_dang_idempotency_lease_fencing.sql`
- `apps/api/src/dang/tools/supabase_execution_persistence.py`
- `apps/api/src/dang/tools/dispatcher.py`
- `apps/api/src/dang/tools/idempotency.py`
- `tests/test_tool_dispatcher.py`

No source code, SQL, database, CI, n8n workflow, Cloudflare deployment, or production setting was modified. No tests were executed.

## 1. Idempotency completion does not check lease expiry
The final six-argument `complete_execution_idempotency` RPC checks organization, key, payload fingerprint, fencing token, and reserved status. It does not require `lease_expires_at > now()`.
A worker whose lease time has expired can therefore complete while its token remains current, if no other worker has reclaimed the reservation yet. Once another worker reclaims it, token rotation fences the old worker; the uncovered interval is between expiry and reclaim.
This differs from `renew_agent_run_lease`, which explicitly requires `expires_at > now()`.
Recommended correction for a future additive migration: require both matching fencing token and unexpired lease in terminal completion; add tests for completion just before expiry, after expiry but before reclaim, and after reclaim by a new token. Confirm the desired lease semantics before changing the SQL contract.

## 2. Approval creation precedes durable idempotency reservation
In `ToolDispatcher.dispatch`, the approval-required path creates/loads and validates the approval, and checks the execution snapshot before calling `reserve_idempotency`. Thus concurrent identical high-risk requests can reach approval creation before the durable idempotency lock is acquired.
The approval table has a partial pending uniqueness key on organization/request/tool/version/fingerprint. The execution snapshot table upserts by approval ID and stores the idempotency key. The dispatcher fingerprint excludes the idempotency key, while the execution snapshot includes it.
Consequently, concurrent/repeated requests with same business payload but different idempotency keys can share a pending approval while replacing its stored key. This is fail-closed for a mismatching continuation but can strand an otherwise valid approval or make the winning key dependent on request ordering.
Required tests: concurrent create with same key; concurrent create with different keys; continuation using each key; same request ID vs different request ID. Decide whether idempotency key is part of approval action identity or whether a pending approval explicitly owns one canonical execution key. Do not alter fingerprint or uniqueness policy without product/security decision.

## 3. Replay request identifier semantics need specification
The dispatcher fingerprint binds tool ID/version, organization, actor, and arguments, but not request_id or trace_id. Durable replay returns the stored response via `_restore_validated_replay`; a valid stored result retains its original request_id. The helper only uses the incoming request_id when constructing an invalid-replay failure.
This may be intentional if request_id identifies the original logical operation, but clients must not assume replay responses carry the current transport request ID. Specify and test the correlation contract before changing response replay behavior.

## 4. Existing controls verified in source
- Database uniqueness on (organization_id, idempotency_key) serializes reservation attempts.
- Reservation locks the existing row with `FOR UPDATE`.
- Payload fingerprint mismatch returns conflict.
- Terminal responses are replayed only for succeeded/failed rows.
- Lease reclaim rotates the UUID fencing token.
- Completion requires the current fencing token, preventing a reclaimed stale worker from completing.
- Dispatcher fingerprint includes authenticated actor identity, preventing another actor from replaying the same key with the same fingerprint.
- In-memory idempotency adapter is explicitly documented as single-process/test-only; production must use shared atomic persistence.

## 5. Priority remediation plan
1. Decide whether lease expiry alone ends completion authority, or whether authority ends only when reclaimed. Align this with run-lease semantics.
2. Define one canonical approval action identity and idempotency-key binding.
3. Define replay request_id behavior and client correlation.
4. Add PostgreSQL concurrency tests for reservation races and lease expiration/reclaim.
5. Add dispatcher concurrency tests for approval-required duplicate requests.
6. Run the full ordered migration chain and tests in disposable PostgreSQL before considering a forward-only migration.
7. Keep the canonical Supabase project unchanged until explicit deployment approval.

## Evidence limits
This is a source-level audit. No database concurrency test or application test was executed. It does not claim runtime exploitability under production timing or successful remediation.
