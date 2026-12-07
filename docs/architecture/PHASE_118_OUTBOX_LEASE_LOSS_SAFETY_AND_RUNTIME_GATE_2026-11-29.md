# Phase 118 — Outbox Lease-Loss Safety and Runtime Gate

Date: 2026-11-29
Branch: `feature/operation-ledger-outbox`

## Scope

Harden the candidate transactional outbox worker against active-lease redelivery and lease-renewal loss. Audit whether the worker is safe to activate in the existing DANG runtime.

## Implemented source changes

1. The candidate migration uses `clock_timestamp()` for lease, retry, and timestamp decisions rather than transaction-start `now()`.
2. The `claim_agent_operation` non-claimable response includes `lease_expires_at`.
3. If an operation is already running under another worker, the outbox event is rescheduled for after the active lease instead of being acknowledged and discarded.
4. The worker now treats a failed/lost lease renewal as an execution safety failure: it cancels the handler task, attempts a fenced transition to `unknown_outcome`, and acknowledges the event only after the outcome is quarantined or the fencing check proves this worker no longer owns it.
5. Added a regression test for handler cancellation and quarantine after lease-renewal loss.
6. The worker now routes by the relational outbox row's `operation_id`, rejects mismatched payload IDs, and retries unsupported event types instead of trusting arbitrary event payload metadata. Regression tests cover both checks.

## Runtime integration audit

The outbox is **not production-wired**:

- `build_agent_core_runtime` still constructs the existing synchronous `ToolDispatcher` with `SupabaseExecutionPersistence` and the external integration provider adapter.
- The current dispatcher does not submit accepted operations through `SupabaseOperationLedger.accept`.
- `create_app` does not construct or schedule `OperationOutboxWorker`.
- The current AgentCore expects synchronous step results to satisfy dependencies between planned tool steps. There is no durable plan/step continuation path that safely resumes multi-step plans after an asynchronous operation.
- Worker execution must resolve the actor's current active organization membership and role from a trusted server-side source. The operation payload must not be trusted to supply role or permissions.
- Approval state and tool policy must be revalidated at execution time using the immutable accepted payload and trusted tenant/actor identity.

These are real integration requirements, not reasons to bypass the existing security checks. The worker remains an injectable processing component only.

## Verification status

- Source files were fetched again after writes and expected markers were confirmed.
- Regression test was added but **not executed**.
- GitHub Actions currently has a no-runner capacity blocker; no CI result is claimed.
- No migration was applied.
- No production worker, scheduler, webhook, or feature flag was enabled.
- No billing/metering, external integration provider workflow, Supabase data, or Cloudflare configuration was changed.
- No merge or deployment was performed.

## Gate

Phase 118 source hardening is implemented, but the outbox feature is **not production-ready** and must not be activated until the trusted operation-acceptance path, tenant-role resolution, approval revalidation, and durable AgentCore step-continuation model are implemented and tested. Canonical migration source recovery remains a separate prerequisite before any database application.
