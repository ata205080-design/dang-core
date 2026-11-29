# DANG Phase 02 — Architecture Compatibility Review (Preliminary)

**Status:** Preliminary read-only findings; no implementation changes.
**Date:** 2026-11-29
**Branch:** `integration/dang-backend-safe-consolidation-2026-11-29`
**Baseline commit:** `e3f579fd1d476e54080b7a032a837cdd0ca1d6aa`

## 1. Existing tool execution persistence

The integration baseline already contains:
- `SupabaseExecutionPersistence` for durable approvals, idempotency reservations, run leases, and run-step persistence.
- `execution_idempotency`, `approval_requests`, and `agent_run_steps` schema contracts in the existing tool execution persistence migration.
- Durable run-step snapshots and resume-state RPCs in the run-step recovery migration.
- A dispatcher that validates tenant tool registration, role policy, tool version, input schema, approval state, and durable idempotency before invoking an executor.

This existing mechanism must remain the execution-level persistence path unless a reviewed design proves a safe replacement or composition.

## 2. PR #4 operation ledger/outbox

PR #4 adds a separate business-operation layer:
- `agent_operations` and `agent_outbox` tables.
- Atomic acceptance plus outbox event creation.
- Actor-scoped operation identity and fingerprinting.
- Leased outbox delivery, operation claims, fencing generations, retries/dead-lettering, and `unknown_outcome` quarantine.
- A typed Supabase adapter and a worker abstraction.

This is not a drop-in replacement for the existing run-step persistence. It appears intended to add durable business-operation acceptance and asynchronous delivery above the execution/run layer. The intended relationship and ownership boundaries must be specified before integration.

## 3. Compatibility findings

| Area | Existing baseline | PR #4 proposal | Preliminary disposition |
|---|---|---|---|
| Tool/run execution | Existing durable run/step persistence | Separate operation ledger | Preserve both concepts; define orchestration boundary |
| Idempotency | Organization + key uniqueness; dispatcher fingerprint currently binds tool, version, organization, arguments | Operation key binds organization, actor, operation type, payload | Review actor binding and key semantics before adopting |
| Worker/leases | Run lease and step recovery RPCs | Separate operation and outbox leases with fencing | Avoid conflating run leases with operation leases |
| Approvals | Existing durable approval requests tied to run/request and payload fingerprint | No replacement proposed | Keep existing approval flow |
| Tenant membership | Existing organization/RLS authorization contracts | Acceptance RPC requires active membership | Verify exact membership schema/status and RPC privilege boundary |
| Database migration | Existing tool execution and run recovery migrations | New source-only operations/outbox migration | Replay on disposable PostgreSQL only before any canonical consideration |
| Runtime | Existing dispatcher uses current persistence adapter | New operation adapter/worker not wired into runtime | No cutover until handler registry, lifecycle, monitoring, and recovery are designed |

## 4. Important dispatcher finding

The existing dispatcher fingerprint currently includes:
- tool ID,
- tool version,
- organization ID,
- tool arguments.

It does not currently include the authenticated actor user ID. PR #4 adds actor identity to this fingerprint and updates tests. This is a plausible defense-in-depth correction because the durable idempotency record is organization-scoped. However, it changes replay identity semantics and must be validated against existing callers, durable replay behavior, approvals, and compatibility tests before applying.

## 5. PR #4 migration review gates

Before considering the migration:
1. Inspect every SQL function and table against the actual organization/member schema.
2. Verify active membership semantics and actor authorization are enforced in the database, not trusted from payload.
3. Review all `SECURITY DEFINER` functions, fixed search paths, execute grants, and RLS.
4. Confirm service-role-only adapter access and prevent any client-side direct table access.
5. Apply the full ordered migration chain to a disposable PostgreSQL database.
6. Run SQL tests for atomic rollback, actor scoping, lease fencing, retries, dead-lettering, and unknown-outcome resolution.
7. Wire the adapter/worker only after a typed handler registry and monitored worker lifecycle are defined.

## 6. Confirmed blockers outside PR #4

- The original seven canonical Supabase migration files are missing from repository trees while their versions remain in the canonical migration ledger. Restore/reproducibility remains a separate blocker.
- The test Cloudflare Worker has missing Supabase bindings recorded in the existing audit and needs positive authenticated E2E proof.
- n8n negative-path checks are evidenced; a valid signed request through the complete intended route remains unproven.
- The n8n Central Execution Agent is inactive/unpublished. Its activation remains gated.

## 7. Recommended minimal integration sequence

1. Preserve existing execution persistence and RAG unchanged.
2. Complete SQL/schema/authorization review of PR #4.
3. Independently validate the actor-bound dispatcher fingerprint patch and its full test suite.
4. Decide whether operation ledger/outbox is required as the business-operation acceptance layer for asynchronous/side-effecting tasks.
5. If approved by tests, integrate only compatible components into this branch; do not merge PR #4 wholesale.
6. Re-run all affected existing tests plus new SQL and worker tests.

No files from PR #4 were transplanted. No migrations, n8n workflow changes, Worker deployments, PR merges, or production changes were performed for this review.
