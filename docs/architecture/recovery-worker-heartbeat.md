# Recovery Worker Lease Heartbeat

## Behavior

The recovery worker renews its database lease while it inspects a run and while its recovery handler is active. The default renewal cadence is one third of the lease duration.

If the database rejects the current fencing token, the worker reports `lease_lost`. If the renewal request fails or times out before a conclusive response, it reports `lease_unconfirmed`. Both cases stop the local recovery task and prevent the worker from starting another action.

## External side-effect safety

Cancelling the local task does not prove that an external external integration provider execution was cancelled. A timeout or lost lease after dispatch is an ambiguous external outcome. The next recovery attempt must inspect the persisted external execution ID and obtain evidence before considering a retry. The worker must not blindly replay a side-effecting operation.

## Limits

The heartbeat improves lease ownership for long-running recovery operations but is not a distributed transaction with external integration provider. The database fencing token protects database step transitions; external tools still require stable idempotency keys and result observation.
