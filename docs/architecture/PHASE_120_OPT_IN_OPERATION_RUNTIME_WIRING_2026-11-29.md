# Phase 120 — Opt-in Operation Runtime Wiring

Date: 2026-11-29
Branch: `feature/operation-ledger-outbox`
Status: Source implementation committed; tests not executed; runtime remains disabled by default

## Implemented

1. Added `SupabaseToolOperationHandler` as the worker execution boundary. It accepts only the versioned `tool.execute.v1` payload contract, checks the payload idempotency key against the authoritative ledger column, resolves current active membership from Supabase using the server-side client, and reconstructs a trusted execution context without accepting role or permission claims from the payload.
2. The handler reloads the tenant-scoped enabled tool/workflow registration and invokes the existing `ToolDispatcher.dispatch` path. That path rechecks tool authorization, version, input schema, approval state/snapshot, idempotency and output validation. Ambiguous executor outcomes are mapped to `unknown_outcome` to avoid blind redelivery.
3. Added worker membership resolution to `SupabaseIdentityProvider`, with explicit authentication, authorization and provider-unavailable outcomes.
4. Added opt-in runtime construction behind `DANG_OPERATION_WORKER_ENABLED=false` by default. Enabling requires a 32-character `DANG_OPERATION_WORKER_WEBHOOK_KEY`; the worker identity is configurable with `DANG_OPERATION_WORKER_ID`.
5. When explicitly constructed, the worker is exposed through a manually invoked internal endpoint `POST /internal/operations/run-batch`, protected by `X-DANG-Operation-Worker-Key`. No scheduler is created and no background loop is started.
6. AgentCore receives the operation ledger only when the worker runtime is explicitly enabled. Its existing single-independent-tool-step durable acceptance gate is retained; multi-step plans continue using the synchronous path.
7. The authenticated Agent API response now includes each step's operation identifier and status when an operation was accepted.

## Tests added

- Worker membership lookup uses the server-side service credential and the current active database role.
- Missing membership and unknown roles fail closed.
- Operation handler rebuilds trusted context from ledger identity and current membership.
- Payload role injection and idempotency-key mismatch are rejected before dispatch.
- Inactive membership is rejected; identity-provider outages are retryable.
- Ambiguous executor outcomes are quarantined.
- Missing/disabled tools fail closed.
- Runtime worker construction is disabled by default and requires an explicit strong key.
- Manual worker endpoint requires the key and runs only on an explicit authenticated request.

## Safety boundaries retained

- No scheduler, startup task, or continuous worker loop was added.
- The worker is not enabled in the repository or production environment.
- No Supabase migration was applied and no database schema/data was changed.
- No external integration provider workflow, webhook, credential, or activation state was changed.
- No billing, Cloudflare, Neon, or external connector state was changed.
- No merge, deployment, or main-branch change was performed.
- Multi-step asynchronous continuation and durable plan persistence are not implemented.
- An authenticated operation status/result retrieval endpoint is not yet implemented.
- The canonical migration source recovery blocker remains unchanged.

## Verification status

- Source files and tests were fetched again from the feature branch after commits.
- Tests have **not** been executed. No test pass is claimed.
- GitHub Actions runner capacity remains an external verification blocker; do not infer a code failure from a job that never acquired a runner.
- The operation worker must remain disabled until tests, database migration-source recovery, staging verification, status retrieval, and the remaining durable-run gates are complete.

## Next phase

Implement authenticated tenant-scoped operation status retrieval and reconcile accepted operation results with the mobile client. Then define durable run/step continuation for multi-step plans using verified existing schema. Do not enable the worker or apply migrations as part of that work without separate verification and approval.
