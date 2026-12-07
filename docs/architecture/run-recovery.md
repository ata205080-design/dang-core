# Durable Run Recovery

DANG persists each run step with its tenant, step index, tool key, provider, `execution_target_ref`, idempotency key, external execution identifier, lease token, and outcome.

## Reconciliation rules

- A provider acceptance response is not proof that the business effect completed.
- An uncertain outcome is recorded as `unknown_outcome`; it is not retried blindly.
- An injected provider-neutral observer may inspect an existing external execution using the trusted target reference and `external_execution_id`.
- A business-effect verifier must confirm the intended state change using trusted evidence.
- Every recovery write is fenced by the current lease token and generation.
- A stale worker cannot complete, fail, or release a step after lease takeover.

The recovery coordinator is provider-neutral. Concrete observer and verifier implementations are injected by the runtime; no external workflow engine is required.
