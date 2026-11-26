# Recovery Batch Runner

## Purpose

The batch runner is the bounded scheduling boundary for recovery. It asks an injected candidate source for at most a configured number of organization-scoped run IDs, then invokes the existing lease-protected single-run worker with bounded concurrency.

## Guarantees

- Candidate discovery is injected; this module does not query the database directly.
- Each candidate includes both organization ID and run ID.
- Duplicate candidates in a batch are rejected.
- The candidate source cannot exceed the requested batch size.
- Concurrency and batch size are bounded.
- A failure for one candidate does not stop other candidates in the same batch.
- Exception details are not copied into batch results, reducing accidental disclosure of internal data.
- The single-run worker still performs the authoritative atomic lease claim and recovery decision.

## Operational boundary

This is a one-shot batch runner, not a resident daemon or a cron scheduler. A deployment scheduler must call `run_batch` at a configured cadence. A production candidate source is still required and must return only eligible runs using the canonical Supabase schema. The current canonical database does not yet contain the execution-step table from the source-only migrations, so production candidate discovery must wait for migration reconciliation and staging validation.

No workflow or service is activated by this module.
