# Phase 31 — Recovery Runtime Capability and Candidate Production Audit
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope and safety
Read-only inspection of recovery runtime composition, verifier registry, worker/action handler, candidate source, observer, and active API wiring. Documentation-only phase. No code, SQL, database, CI, n8n, Cloudflare, or production configuration changed. No tests were executed.

## 1. Recovery verifier registry is constructed empty
`_configured_recovery_runner` in `apps/api/src/dang/app.py` constructs `ToolEffectVerifierRegistry()` with no verifier mapping and passes it to `build_recovery_batch_runner`.
The registry returns false whenever a step's tool_key has no explicitly registered verifier. Since the configured runtime supplies no verifiers, every business-effect verification attempt is fail-closed. The worker cannot mark an external step succeeded through this runtime as currently composed.

## 2. Recovery action handler supports only evidence verification
`SupabaseRecoveryActionHandler.handle` only performs the `VERIFY_EXTERNAL_RESULT` action. For other actions it returns a deferred result requiring a separately authorized executor.
The worker's delegatable set also includes `START_PENDING_STEP` and `CONTINUE_AFTER_COMPLETED`, but these currently result in deferred responses from the handler. This is safe (no unintended side effect), but it means those action names are not implemented by the configured recovery runtime.

## 3. n8n observer evidence is an execution reference, not business-effect proof
The observer verifies returned workflow ID, reads execution state and detects whether runData exists. It constructs an `n8n://...` evidence reference when n8n reports success and runData is present.
That reference proves only that n8n has an execution record with output data. The independent BusinessEffectVerifier must query the actual business system (scoped to organization and run) to prove the intended effect. It must not trust n8n status/output alone.

## 4. Recovery candidate production depends on persisted Agent Runs
The candidate source calls `list_recoverable_agent_runs` and expects durable run rows. In the inspected active `/v1/agent/run` path and `AgentCore.handle`, no run creation/initialization is performed. This creates a composition gap: unless another explicitly wired producer creates agent_runs and run_steps, the recovery candidate queue may remain empty. The source-level audit found no such producer in the active request path.

## 5. Current effective behavior
- Read-only n8n observation is configured.
- Lease claim/renewal and fencing primitives are configured for recovery.
- Candidate discovery is configured but depends on durable runs being created elsewhere.
- No business-effect verifiers are registered.
- Pending-step start and continuation actions are intentionally deferred by the current handler.
- No automatic retry or external side-effect dispatch occurs in this recovery handler.
Therefore, this runtime is a guarded observation/defer mechanism, not a complete automatic recovery engine.

## 6. Required completion gates
1. Wire durable run creation and step persistence into the Agent Core lifecycle.
2. Define per-tool BusinessEffectVerifier implementations only for supported business tools; verify against the authoritative external system and tenant scope.
3. Keep unknown/unsupported tool effects fail-closed and manual-review-only.
4. Implement a separately authorized continuation executor for pending steps and post-completion plan continuation, with atomic claim, stable idempotency, and approval checks.
5. Verify observer output is never treated as proof of business effect.
6. Add tests for empty verifier registry, known verifier success/failure, tenant mismatch, absent run producer, pending-step deferral, continuation deferral, and lease loss during verification.
7. Only enable recovery scheduling after these tests pass in a disposable environment.

## Evidence limits
This is a source-level composition audit, not a runtime test. It does not assert that no other branch or external service can create runs. It confirms only that the inspected active API/AgentCore path does not do so and that the configured recovery runtime passes an empty verifier registry.
