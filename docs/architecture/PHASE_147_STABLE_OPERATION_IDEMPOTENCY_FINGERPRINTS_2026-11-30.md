# Phase 147 — Stable Operation Idempotency Fingerprints

Date: 2026-11-30

## Change

The durable tool-operation fingerprint no longer includes request and trace identifiers from the serialized dispatch payload.

The fingerprint still binds:
- fingerprint version,
- organization ID,
- authenticated actor user ID,
- operation type,
- tool identity and version,
- provider/target reference,
- tool arguments,
- idempotency key and approval reference.

The persisted operation payload retains request and trace IDs for audit and correlation. Only the fingerprint input omits those volatile observability fields.

## Rationale

A client may safely retry an operation with the same idempotency key while creating a fresh HTTP request ID or trace ID. Those identifiers must not turn an otherwise identical logical operation into an idempotency conflict.

Organization and actor identity remain part of the fingerprint, so the same key and payload used by a different organization or actor do not become a cross-tenant replay.

## Validation added

A dispatcher unit test accepts the same logical operation twice with fresh request and trace IDs and verifies:
- both requests produce the same fingerprint,
- persisted request IDs remain distinct,
- the external executor is not invoked during acceptance.

## Gate

Source and test changes are committed. CI execution and the full test suite have not yet been verified. This phase does not apply database migrations, activate workers, change production settings, or deploy the service.
