# Phase 221-D — Python Persistence Adapter and RPC Contract Reconciliation

Date: 2026-12-02  
Repository: `ata205080-design/dang-core`  
Branch: `feature/backend-architecture-alignment`  
Parent: `d2b02ee9bc172861ba0df8cf793708a697b45d48`

## Scope and coverage

This is a focused reconciliation of the 15 high-value persistence, identity, registry, and adapter modules previously identified. It is not an exhaustive audit of the full API Python tree.

Reviewed modules:
- `integrations/supabase_identity.py`, `integrations/supabase_rest.py`
- `tools/supabase_registry.py`, `tools/supabase_execution_persistence.py`, `tools/operation_ledger.py`, `tools/approvals.py`
- `core/harness_persistence.py`, `core/durable_run.py`
- `knowledge/supabase_repository.py`
- `conversations/store.py`
- `billing/service.py`
- `privacy/adapters.py`, `privacy/finalizer.py`, `privacy/manifest.py`, `privacy/runner.py`

The reviewed modules contain **43 explicit RPC call sites** across durable runs, approvals, knowledge, conversations, billing, transactional operations/outbox, and account deletion. The conversation store dispatches five RPC names through one typed helper, so those names were checked at their call sites rather than counted as five literal `.rpc()` expressions.

## RPC contract reconciliation

The call names and JSON argument keys were compared with the current final definitions in the repository's migration chain, including later `CREATE OR REPLACE`, explicit `DROP FUNCTION` and replacement, and service-role grant changes.

### Result

No definite name/argument-key mismatch was found in the reviewed 43 RPC call sites.

The reviewed contracts include:

| Domain | Python RPC contracts |
|---|---|
| Durable runs and checkpoints | create/get, claim, renew/release lease, suspend/resume, complete, idempotency reserve/complete, record step, resume state |
| Approvals | create request, immutable execution snapshot read, pending inbox, decision |
| Knowledge | create document, begin/fail ingestion, status, worker chunk replacement, user chunk replacement, dense and lexical search |
| Conversations | create, append user message, append assistant message, get context, save memory |
| Billing | trusted usage metering |
| Transactional operations | accept, claim/renew/complete/fail outbox, claim/renew/reconcile/status/resolve/complete operation |
| Privacy | inventory, fenced mutation, resource verification |

Important reconciliations:
- Approval creation evolves from a seven-argument function to an eight-argument function carrying the immutable execution snapshot. The later migration explicitly drops the old signature before creating the new one; Python sends the eight matching keys.
- Idempotency completion's final SQL signature includes the lease token, matching the Python payload.
- Conversation creation's final signature includes the request ID, matching the Python payload. The earlier definition is superseded by later migrations.
- The latest account-deletion adapter invokes the fenced mutation RPC with six arguments matching the latest six-argument SQL signature.
- The latest billing usage function is service-role-only. The Python billing adapter intentionally omits a caller token and uses the trusted server credential; the SQL function also enforces `auth.role() = 'service_role'`.

This is a static source reconciliation only. It does not prove that the migration chain has been applied or that PostgREST has refreshed its schema cache in any live environment.

## Direct PostgREST table access

The reviewed direct table access is narrow and tenant-filtered:
- `organization_members`: active membership resolution filters by both `organization_id` and `user_id`; user-facing authentication uses the caller bearer token, while background worker resolution uses the trusted server credential.
- `tool_registry`: list and get operations filter by `organization_id`; the list operation also filters enabled rows and caps results.
- The shared REST client rejects `select_one` and `select_many` calls without an `organization_id` filter, validates table identifiers, caps result counts, and uses the caller bearer token when one is supplied.
- Storage upload uses a user bearer token; trusted worker download and deletion use the service credential through separate methods.

The current direct-read inventory in these reviewed modules does not demonstrate unscoped tenant table reads. This conclusion is limited to the reviewed modules.

## Findings and follow-up risks

1. **Dynamic RPC dispatch:** conversation persistence passes the RPC name through a helper parameter. Current call sites are fixed literals, but a full-tree scan is still needed to find other dynamically constructed function names and ensure they cannot be influenced by untrusted input.
2. **Generic table identifier boundary:** the REST client validates that a table identifier is syntactically safe, not that it belongs to a strict application table allowlist. Current reviewed callers use fixed literals. Consider a closed allowlist to reduce future misuse.
3. **Trusted credential boundary:** background RPCs intentionally omit `access_token`, causing the service credential to be used. This is a powerful boundary and must remain restricted to server-side worker/service code; add a static architecture test that prevents these adapters from being imported into request-facing untrusted paths.
4. **RPC schema-cache gate:** after migration replay, run PostgREST schema-cache reload/visibility checks and execute each reviewed RPC under the exact intended role. Static signature agreement alone cannot verify PostgREST named-argument resolution, effective grants, RLS behavior, or function ownership.
5. **Coverage gap:** the full API tree contains 135 Python source files. This phase reviewed 15 high-value modules only. Remaining API modules—especially Google Play webhook processors, knowledge ingestion queue/worker adapters, privacy queue/factory, API route dependencies, and any direct SQL/REST integrations—must be scanned before Phase 221 can close.
6. **Test coverage gap:** adapter unit tests exist, but the next gate needs one generated contract inventory connecting every literal Python RPC call and argument key to the final SQL function signature, plus role-based integration tests on PostgreSQL 17/Supabase-compatible infrastructure.

## Gate

**Phase 221-D: focused 15-module persistence adapter and 43-call-site RPC reconciliation recorded; no definite mismatch found in this reviewed scope.**

Phase 221 remains open. Full Python-tree coverage, exact SQL argument/type/default reconciliation across every call site, role/grant checks, function ownership, extension compatibility, and PostgreSQL 17 replay are still required.

No database was contacted, no SQL was executed, no migration or production data was changed, and no deployment, merge, or worker activation occurred.
