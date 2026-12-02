# Phase 212 — Account Deletion Identity Redaction Gap Audit

Date: 2026-12-01  
Branch: `feature/backend-architecture-alignment`  
Audited head: `ab30d0e077ec7384ad934b6f7483b9234a741e9f`  
Scope: source-level audit of the Phase 210 identity-redaction migration, deletion manifest/adapter ordering, operation idempotency contract, preflight blockers, and CI evidence.

## Executive result

**Phase 212 is not a release gate pass.** The identity-redaction migration exists and its focused disposable SQL test currently passes in CI, but the implementation does not yet satisfy the previously documented deletion policy. Do not enable the deletion worker, execute this migration against the canonical Supabase project, or finalize Auth deletion.

No source code or SQL was changed in this audit. This report is documentation-only.

## Findings

### P0 — Operation idempotency scope is lost when actor identity is redacted

Evidence:
- `supabase/migrations/20261129100000_dang_operation_ledger_transactional_outbox.sql` defines `agent_operations_idempotency_scope` as UNIQUE on `(organization_id, actor_user_id, operation_type, idempotency_key)`.
- The same migration's `accept_agent_operation` requires a non-null `p_actor_user_id` and resolves replays using that actor UUID.
- `20261201120000_dang_account_deletion_identity_redaction.sql` sets `agent_operations.actor_user_id = NULL` and adds no stable actor-subject key or mapping.

PostgreSQL unique constraints treat NULL values as distinct by default. Once actor IDs are nulled, the original uniqueness scope is no longer enforced for those rows; the existing acceptance RPC also cannot replay against the deleted actor because it rejects a null actor. This contradicts the Phase 210 design decision to preserve idempotency with a random, non-reversible actor subject key.

Required remediation:
- Design a stable, random, non-reversible actor subject key for historical operation rows.
- Make the uniqueness and replay lookup contract use that key without restoring or retaining the deleted Auth UUID.
- Add SQL regression tests for repeated same-key/same-fingerprint requests and conflicting fingerprints after identity redaction.
- Verify tenant scoping and ensure a new actor cannot inherit another deleted actor's idempotency namespace.

### P0 — Sensitive execution snapshots and payloads are not scrubbed

The migration contains no references to the following sensitive stores:
- `agent_run_steps.input_snapshot` / `output_snapshot`
- `approval_execution_payloads.execution_snapshot`
- `agent_operations.payload` / `result`
- `agent_outbox.payload`
- `execution_idempotency.response`

The migration redacts selected run summaries/metadata and actor IDs, but that is not equivalent to scrubbing these execution payloads. A deleted user's sensitive data can therefore remain in durable execution history.

Required remediation:
- Define an explicit retention/redaction policy for each payload store.
- Inventory and redact by captured stable record IDs before attribution changes.
- Preserve non-sensitive audit metadata and operation outcomes where legally/operationally required.
- Add positive and negative SQL tests proving target-user payloads are scrubbed and unrelated tenant records remain unchanged.

### P1 — Preflight does not explicitly inspect pending approval rows or all lease state

The replacement `inspect_account_deletion_preconditions(uuid)` checks active run-step statuses and operation/outbox statuses. It does not directly query `approval_requests` for pending approvals, and it does not explicitly inspect the Durable Run lease records.

A pending approval can exist independently of a currently active run-step row. Likewise, a status-only check is not a substitute for checking every lease/fencing record that the deletion policy requires to be settled.

Required remediation:
- Add explicit pending-approval preflight coverage.
- Inspect run, run-step, operation, and outbox lease state using the authoritative lease tables and expiry/fencing semantics.
- Add fixtures for pending approvals without a matching active run step, expired-but-unresolved leases, and in-flight outbox deliveries.

### P1 — Resource execution order remains alphabetical, not dependency-driven

Evidence:
- `apps/api/src/dang/privacy/adapters.py` builds adapters with `sorted(USER_DELETION_REQUIRED_RESOURCES)`.
- `apps/api/src/dang/privacy/worker.py` sorts adapters again by `resource_key` and executes them in that order.

This contradicts the Phase 210 design requirement for an explicit dependency graph. It makes ordering an incidental consequence of resource names and risks changing behavior when a resource key is renamed or added.

Required remediation:
- Define a reviewed, explicit ordered dependency plan (or DAG) with preconditions and postconditions.
- Reject missing, duplicate, or cyclic dependencies at construction time.
- Test the exact execution order and failure behavior between dependent resources.

### P1 — Approval/operation redaction policy is not fully aligned with the design

The migration's trigger automatically changes a pending approval to `cancelled` when its requester ID is nulled. The Phase 210 design specified that requester/approver IDs should be anonymized only after all pending approvals have reached a terminal state, with preflight preventing deletion while approvals remain pending.

The current implementation therefore embeds a policy choice (automatic cancellation) that differs from the documented gate and is not accompanied by an explicit product/legal decision record.

Required remediation:
- Confirm whether account deletion is allowed to cancel pending approvals or must block until a human/system decision is terminal.
- Make the preflight, trigger, worker policy, and tests implement the same approved rule.
- Retain the approval audit trail without retaining direct Auth identity.

## Verified CI evidence on audited head

GitHub check-runs for `ab30d0e077ec7384ad934b6f7483b9234a741e9f`:
- Python Quality: success.
- Durable Run PostgreSQL Contract: success.
- Squid Egress Proxy Runtime: success.
- Google Play RTDN Ordering: success.

These are GitHub-hosted CI results. They do not prove equivalence to the canonical Supabase database, do not recover the seven missing historical baseline migrations, and do not authorize a production migration or worker activation.

## Unresolved baseline gate

The following seven authoritative historical SQL sources remain missing and must be recovered byte-for-byte from a trusted original workspace or verified backup:

1. `20261116100312_dang_initial_private_schema.sql`
2. `20261116100324_dang_security_and_fk_index_hardening.sql`
3. `20261116185828_dang_auto_create_profile_on_signup.sql`
4. `20261126150525_dang_multitenant_core_v1.sql`
5. `20261126150631_dang_rls_hardening_and_fk_delete_scope.sql`
6. `20261126150925_dang_rls_tenant_scoping_and_rag_v1.sql`
7. `20261126151030_dang_rls_policy_performance_and_fk_indexes.sql`

No reconstruction from schema snapshots is permitted. The strict migration-baseline gate remains mandatory before claiming a complete ordered migration replay.

## Safety and scope

- No production Supabase query, migration, or data mutation.
- No Auth Admin deletion.
- No Render deployment or worker activation.
- No AgentCore-to-Durable-Run integration.
- PR #7 remains open, Draft, and unmerged, with base `feature/dang-core-google-audio-integration`.
- Canonical Supabase project remains `xxcofgrqofonjqrckkze`.

## Next phase

**Phase 213 — Design and implement the idempotency-preserving actor subject contract**, but only after its schema impact is reviewed against the missing baseline and the sensitive-payload/preflight gaps are incorporated into one coherent deletion plan. Until then, keep account deletion execution disabled.
