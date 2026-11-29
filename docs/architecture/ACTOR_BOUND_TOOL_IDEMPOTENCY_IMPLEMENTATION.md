# Actor-Bound Tool Idempotency — Implementation Note

Status: code change prepared on an isolated feature branch; test execution and CI are not yet verified.

## Change

The canonical tool-execution request fingerprint now includes the authenticated `TrustedExecutionContext.user_id` as `actor_user_id`, in addition to organization, tool ID/version, and arguments.

This binds a replay to the actor that originally submitted the tool execution. Reusing the same organization-level key from another actor produces a different fingerprint and is rejected as an idempotency conflict by the existing durable reservation RPC. The in-memory adapter also uses the same fingerprint.

The approval fingerprint fixtures were updated to use the same canonical fields. A durable-dispatch regression test asserts that a different actor produces a different fingerprint and does not invoke the executor.

## Important scope limitation

This is a defense-in-depth compatibility step, not the final generic operation-ledger design.

The database uniqueness constraint remains `(organization_id, idempotency_key)`. Therefore, different actors cannot independently use the same key within one organization; the second actor receives a conflict rather than an independent operation record. This prevents cross-actor replay but does not yet satisfy the fully actor-scoped uniqueness tuple:

`(organization_id, actor_user_id, operation_type, idempotency_key)`.

A future forward-only migration must account for existing records, safely backfill actor and operation type, and introduce the new uniqueness contract without editing historical migrations. The current record's `request_id` may not be sufficient for a reliable backfill in every historical case; orphaned or ambiguous rows need an explicit migration policy rather than guessed ownership.

## Not included

- No database migration was created or applied.
- No Supabase project was accessed or changed.
- No transactional outbox or generic operation state machine was implemented.
- No claim of exactly-once external side effects is made.
- No n8n activation, Cloudflare deployment, production deployment, pull request merge, or production change occurred.

## Verification required

Run the focused tool-dispatcher and persistence tests, then the complete API test suite and Ruff. Verify the CI workflow after the branch commit. Only after these pass should the next migration design be finalized.
