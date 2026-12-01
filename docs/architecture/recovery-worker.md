# Recovery Worker

## Scope

`RecoveryWorker.run_once` is the bounded worker entry point for one organization-scoped run. It does not scan the database or run as a background process by itself; a scheduler/queue consumer must supply candidate run IDs.

## Processing contract

1. Claim the run using the database-backed atomic lease.
2. Stop without inspection or side effects if the lease is busy, missing, or not claimable.
3. Inspect persisted run steps and, where required, observe the original provider execution.
4. Delegate only pending-step start, evidence verification, or continuation after all persisted steps are complete.
5. Defer approval waits, active external executions, ambiguous outcomes, invalid states, and retries that are not proven safe.
6. Release the exact worker lease in a `finally` block, including when the handler raises.

The action handler must pass the fencing token to every database write and must use the existing idempotency contract before dispatching a business effect. It must not treat provider acceptance as success.

## Explicit limitations

- This worker is a single-run processing primitive, not a deployed polling service.
- Candidate discovery, scheduler lifecycle, concrete action handlers, provider execution lookup, and evidence verification still require integration.
- The required database migrations remain source-only until the canonical migration history is recoverable and a disposable-database replay succeeds.
- Automatic retry of failed or ambiguous external actions is deliberately disabled.
