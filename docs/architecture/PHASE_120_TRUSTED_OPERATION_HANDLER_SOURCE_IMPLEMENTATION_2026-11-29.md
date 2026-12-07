# Phase 120 — Trusted Operation Handler Source Implementation

Date: 2026-11-29
Branch: `feature/operation-ledger-outbox`
Status: Source implementation added; not runtime-wired; tests not executed

## Implemented

### 1. Trusted worker membership resolution

Added `SupabaseIdentityProvider.resolve_active_membership` for background-worker use.

- Queries `organization_members` with organization ID, actor user ID, and `status=active` filters.
- Uses the server-side Supabase service credential because a background worker does not possess the caller's access token.
- Validates the returned organization ID, user ID, status, and allowlisted role.
- Returns the role from the current database membership row.
- Rejects missing/inactive membership and unknown roles.
- Does not accept role or permission claims from an operation payload.

### 2. Typed operation execution handler

Added `SupabaseToolOperationHandler` for the `tool.execute.v1` operation type.

- Requires a closed, versioned payload contract.
- Rejects unexpected payload keys, including caller-supplied role claims.
- Uses organization ID and actor ID from the claimed relational operation row.
- Checks that the payload idempotency key exactly matches the ledger's relational idempotency key.
- Resolves the actor's current active membership before tool lookup or dispatch.
- Reloads the tenant-scoped tool definition.
- Rebuilds `TrustedExecutionContext` using the current database role and derives only the tool execution permission for an allowed role.
- Calls the existing `ToolDispatcher`, preserving its policy, version, input schema, approval, durable idempotency, executor, and output validation gates.
- Maps membership/provider failures to terminal denial or retryable pre-execution failure as appropriate.
- Maps ambiguous dispatcher outcomes to `unknown_outcome` so the worker will not blindly repeat an external side effect.

### 3. Regression coverage added

Added tests for:

- service-role membership lookup and current database role;
- missing membership and unknown role rejection;
- trusted context reconstruction from relational actor/tenant identity;
- idempotency-key mismatch rejection;
- rejection of payload role injection;
- inactive actor rejection;
- identity-provider outage retry behavior;
- ambiguous dispatcher outcome quarantine;
- missing/disabled tool fail-closed behavior.

## Deliberately not done

- The handler is not wired into `build_agent_core_runtime` or `create_app`.
- No worker, scheduler, webhook, or background task was activated.
- No dispatcher acceptance path calls `SupabaseOperationLedger.accept` yet.
- No operation status endpoint or durable multi-step continuation was added.
- No approval snapshot contract was changed.
- No database migration was applied or modified.
- No Supabase, external integration provider, billing, Cloudflare, or production state was changed.
- No merge or deployment was performed.

## Verification

- All four changed source/test files were fetched again from the feature branch after writes.
- The branch head was confirmed as `b5b8ae13a7427777e1446310a68059a0a9734006`.
- The new identity and operation-handler test cases are source additions only; **they have not been executed**.
- GitHub Actions runner capacity remains a known blocker. No test-pass claim is made.

## Remaining gate

Before runtime wiring, implement and test the dispatcher acceptance boundary and immutable operation snapshot. Then verify how the existing run/step schema creates and stores a durable run and plan. Do not treat `plan_id` as a persisted `agent_runs.id` without evidence from the recovered canonical schema. Keep the outbox disabled until acceptance, approval revalidation, run continuation, status retrieval, and test gates are complete.
