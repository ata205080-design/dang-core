# Durable Run Recovery

## Safety model

The coordinator is deliberately read-only. It inspects the persisted run-step sequence and, for an existing external execution, asks an injected observer for its current status. It never starts, retries, or publishes an external side effect.

## Decisions

- Completed and skipped steps are not repeated.
- Pending steps are eligible to be scheduled by a future worker.
- Approval-pending steps stop recovery.
- A running step with an external execution reference is observed, not resubmitted.
- A provider success status is not sufficient by itself: result data and an evidence reference are required before verification.
- A running step without an external execution reference is ambiguous and requires review.
- Failed steps are not retried until an atomic run-level lease claim and downstream idempotency guarantees exist.

## Persisted observer reference

Each external step now persists both the provider target reference and execution ID. This is necessary because provider execution lookup requires the workflow and execution references. The step persistence RPC also rejects writes from a stale lease token and preserves the original workflow, execution and idempotency references.

## Explicit implementation boundary

This module is a deterministic recovery planner, not a background worker. A production worker still requires:
1. An atomic tenant-scoped run claim with lease expiry and fencing token.
2. An authenticated provider-neutral execution observer.
3. A verifier that validates the business effect, not just the provider's terminal status.
4. An outbox or idempotent adapter contract for every external side effect.
5. A scheduled worker and operational monitoring.

No external integration is activated and no Supabase migration is applied by this change.
