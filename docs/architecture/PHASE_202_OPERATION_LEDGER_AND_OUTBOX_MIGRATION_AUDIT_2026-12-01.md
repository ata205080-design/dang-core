# Phase 202 — Transactional Outbox and Operation Ledger Migration Audit

Date: 2026-12-01  
Audited branch: `feature/backend-architecture-alignment`  
Audited head before this report: `dbc314ee761d681fe9986cd21e97aa9a27f53727`  
Scope: source-level audit of the two operation-ledger/outbox migrations present in the active PR change set, plus their SQL contract test. This is a focused continuation of Phase 201, not a claim that all feature migrations have now been audited.

## 1. Executive result

The two inspected migrations define a coherent source-level transaction/outbox and lease lifecycle:

1. operation acceptance inserts the durable operation and its outbox event in one transaction;
2. operation identity is scoped by tenant, actor, operation type, and idempotency key;
3. operation workers claim with a monotonically increasing lease generation and random fencing token;
4. expired in-flight operations are quarantined as `unknown_outcome` rather than automatically retried;
5. outbox delivery has independent claim/ack/fail semantics and a lease token;
6. a follow-up migration adds fenced outbox lease renewal for long-running handlers.

The associated SQL contract test exercises atomic rollback, actor/tenant read scoping, idempotency replay/conflict, outbox reclaim/fencing, lease renewal, secret-key filtering, unknown-outcome resolution, and dead-letter behavior.

This is source review plus the already observed successful disposable PostgreSQL 17 CI run #247 on the audited head. It is not proof of canonical Supabase deployment or live catalog equivalence.

## 2. Exact files inspected

- `supabase/migrations/20261129100000_dang_operation_ledger_transactional_outbox.sql`
- `supabase/migrations/20261129120000_dang_outbox_lease_renewal.sql`
- `supabase/tests/operation_ledger_outbox.sql`
- `supabase/migrations/README.md`
- `docs/database/migration-reconciliation.md`
- `docs/database/baseline-migrations.json`

Phase 201 separately inspected the 14 execution/approval/run-step/lease/recovery/Durable Run migration files listed in its report.

## 3. Operation ledger migration findings

### 3.1 Schema and tenant identity

`agent_operations` is scoped to `organizations` and `auth.users`; its idempotency uniqueness key is the tuple `(organization_id, actor_user_id, operation_type, idempotency_key)`. It stores request fingerprint version/value, request ID, bounded JSON payload/result, retry state, lease token/generation/worker/expiry, and terminal timestamp.

The outbox row is scoped to organization and operation, with a unique `(operation_id, event_type)` constraint. Lease and delivery consistency checks prevent partially populated lease tuples and disagreement between delivered status and `delivered_at`.

Both tables enable RLS and revoke direct table privileges from `public`, `anon`, `authenticated`, and `service_role`; the intended access path is through narrowly granted RPCs.

### 3.2 Atomic acceptance and idempotency

`accept_agent_operation` checks required identifiers, operation/key/fingerprint bounds, and a non-null JSON object payload. It verifies active organization membership, inserts the operation with a tenant/actor/type/key uniqueness constraint, and inserts the outbox event in the same PostgreSQL transaction. A duplicate key locks and reloads the existing operation; matching fingerprint returns replay, mismatch returns conflict.

The SQL test injects an outbox insert failure and verifies the operation insert rolls back. It also checks replay, fingerprint conflict, and independent actor namespaces.

Important trust boundary: the acceptance RPC accepts organization and actor IDs as parameters and is granted only to `service_role`. The API/service caller must derive both from verified server-side authentication and must never forward model-selected or client-asserted tenant/actor identity. The SQL function itself does not derive `auth.uid()` for this service-role-only path.

### 3.3 Operation execution and recovery

The claim RPC locks the operation row, accepts only eligible statuses and due retry times, increments attempt count and lease generation, and issues a fresh random token. Renewal requires matching tenant, operation, worker, token, generation, running status, and a lease that has not already expired.

Expired running operations are changed to `unknown_outcome`, with lease credentials cleared and a terminal timestamp. The comments and tests intentionally avoid automatic retry after a potentially successful external side effect. A manager-only resolution path validates active owner/admin/manager membership, filters result data, and writes an audit event.

### 3.4 Result secret filtering

The SQL helper recursively inspects JSON objects and arrays for sensitive key fragments such as password, secret, token, authorization, cookie, credential, and API-key variants. Operation completion and unknown-outcome resolution reject non-object, oversized, or sensitive-key results.

This is key-name filtering, not semantic secret detection. It does not prove that secret values cannot be stored under innocuous field names. Callers must still minimize payloads/results and apply Python-side redaction; database enforcement is defense in depth.

## 4. Outbox lifecycle and lease renewal

The outbox claim RPC uses `FOR UPDATE SKIP LOCKED`, reclaims expired processing leases, increments attempts, and issues a new random lease token. A stale token cannot acknowledge or renew a reclaimed event. Failed delivery is returned to pending with bounded delay or moved to dead-letter when attempts are exhausted.

The second migration adds `renew_agent_outbox_lease`, requiring a currently processing row, matching token, and a lease that is still live. It rejects resurrection of an expired lease. Execute is revoked from broad roles and granted to `service_role`.

The SQL contract test explicitly exercises expired-lease rejection, fresh-token reclaim, current-token renewal, stale-token rejection, successful acknowledgement, and dead-lettering after exhaustion.

## 5. Security and dependency observations

- Both migrations use SECURITY DEFINER RPCs with an empty `search_path`.
- Broad execute privileges are revoked and the intended service-role RPC grants are explicit; the operation-status read RPC is separately tested for authenticated-only access.
- RLS is enabled on operation and outbox tables, with direct table privileges revoked. Effective owner, policy, and grant state still requires catalog verification after a complete authoritative migration replay.
- The migration depends on baseline objects including `organizations`, `organization_members`, `auth.users`, and `audit_events`. The exact historical SQL bodies for the seven canonical baseline migrations remain absent.
- The Python caller must enforce trusted server-derived actor/tenant context, idempotent external side effects, bounded egress, and safe handling of unknown outcomes. Redis/Celery must not become the durable source of business-operation state.

## 6. Findings requiring continued attention

1. **Server identity binding is a hard precondition.** Service-role RPCs accept actor/tenant IDs as arguments. Every caller must derive them from authenticated server context and reject client/model-supplied substitutions. This phase did not perform a full call-site audit.
2. **Key-name redaction is not complete DLP.** Sensitive values under benign keys can evade the SQL helper. Keep payload minimization and Python-side filtering; consider explicit allowlisted result schemas for high-risk tools.
3. **Outbox and operation leases are distinct.** Worker orchestration must renew both while handling a long-running operation and must stop on loss of either lease. The database functions do not themselves guarantee atomic dual renewal.
4. **External side-effect ambiguity is intentionally terminal/quarantined.** Operational tooling and manager resolution need a verified external-effect evidence trail; do not convert `unknown_outcome` into an automatic retry.
5. **No live canonical comparison was performed.** Function ownership, final overloads, grants, RLS policy behavior, trigger state, and baseline foreign keys remain unverified against the canonical project.

No deterministic SQL defect was confirmed by this source review. The observations above are trust-boundary and completeness requirements, not claims that a production security bypass was found.

## 7. Validation evidence and limits

- The audited head `dbc314ee761d681fe9986cd21e97aa9a27f53727` has successful automatic GitHub CI runs: Python Quality #3908, Squid Egress Proxy Runtime #1368, and Durable Run PostgreSQL Contract #247.
- The PostgreSQL workflow is a disposable PostgreSQL 17 validation environment. It does not supply or recover the seven missing canonical baseline SQL sources and does not prove production deployment.
- No canonical Supabase query or mutation was performed for this phase.
- No migration, application code, secret, Render service, Redis service, or external integration was changed.

## 8. Migration inventory limitation

The migration README and reconciliation record have different historical inventory counts (33 in the README and later 39 in the reconciliation). The current reconciliation states 39 tracked feature migrations. Phase 201 audited 14 named migrations; this phase audited the two operation-ledger/outbox migrations named above. This report does not claim the remaining feature migration files have all been individually inspected. A canonical full inventory must be enumerated from the exact branch tree before a completion percentage or full-audit claim is made.

## 9. Release gates and next order

1. Enumerate the exact 39 tracked feature migration paths from the active branch tree and reconcile the stale README count.
2. Audit the remaining migration families individually, including their baseline dependencies, RLS, grants, triggers, RPC overload replacement, and tenant boundaries.
3. Recover the seven original baseline SQL files byte-for-byte from the original workspace or a verified authoritative backup. Do not synthesize placeholders or reconstruct historical SQL.
4. Replay the full baseline + feature chain on disposable PostgreSQL 17, then compare the canonical catalog read-only.
5. Keep AgentCore disconnected from Durable Run until baseline recovery, full migration/runtime tests, and approval-specific durable resume gates all pass.
6. Keep PR #7 open, Draft, unmerged, and based on `feature/dang-core-google-audio-integration`. No production migration or deployment without explicit approval.

## 10. Phase outcome

- Operation ledger/outbox source audit: **completed for the two named migrations**.
- Associated SQL contract test review: **completed**.
- Full remaining feature migration audit: **not completed**.
- Canonical DB verification and production migration: **not performed**.
- Production DB, application code, SQL migration files, secrets, Render, Redis, and deployment: **unchanged**.
