# Recovery Candidate Source

The recovery candidate source discovers tenant-scoped durable runs that are eligible for reconciliation. It must be constructed with a server-side Supabase service-role client.

Security requirements:
- Never expose the service-role client or key to a browser, model prompt, untrusted integration payload, or tenant-controlled workflow.
- Scope every candidate query by organization and eligible run state.
- Return only the identifiers and metadata required by the recovery coordinator.
- Keep candidate discovery separate from execution observation and business-effect verification.
- Do not mutate a run or release a lease during discovery.
