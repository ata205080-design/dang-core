# Recovery Worker Lease Heartbeat

## Behavior

The recovery worker now renews its database lease while it inspects the run and while its recovery handler is active. The default renewal cadence is one third of the lease duration.

If renewal returns anything other than `acquired`, or the renewal request fails, the worker cancels its local recovery task, reports `lease_lost`, and does not start another action. The release operation remains fenced by organization, run, worker ID, and lease token.

## External side-effect safety

Cancelling the local task does not prove that an external n8n execution was cancelled. A timeout or lost lease after dispatch is therefore an ambiguous external outcome. The next recovery attempt must inspect the persisted external execution ID and obtain evidence before considering a retry. The worker must not blindly replay a side-effecting operation.

## Limits

The heartbeat improves lease ownership for long-running recovery operations but is not a distributed transaction with n8n. The database fencing token protects database step transitions; external tools still require stable idempotency keys and result observation.
