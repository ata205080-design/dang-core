# Run Recovery Coordinator

## Safety model

The coordinator is deliberately read-only. It inspects the persisted run-step sequence and, for an existing external execution, asks an injected observer for its current status. It never starts, retries, or publishes an external side effect.

## Decisions

- Completed and skipped steps are not repeated.
- Pending steps are eligible to be scheduled by a future worker.
- Approval-pending steps stop recovery.
- A running step with an external execution reference is observed, not resubmitted.
- An n8n success status is not sufficient by itself: result data and an evidence reference are required before verification.
- A running step without an external execution reference is ambiguous and requires review.
- Failed steps are not retried until an atomic run-level lease claim and downstream idempotency guarantees exist.

## Explicit implementation boundary

This module is a deterministic recovery planner, not a background worker. A production worker still requires:
1. An atomic tenant-scoped claim with lease expiry and fencing token.
2. A persisted workflow ID alongside the external execution ID.
3. An authenticated n8n execution observer.
4. A verifier that validates the business effect, not just n8n's terminal status.
5. An outbox or idempotent adapter contract for every external side effect.
6. A scheduled worker and operational monitoring.

No n8n workflow is activated and no Supabase migration is applied by this change.
