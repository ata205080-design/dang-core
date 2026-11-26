# Durable Run Recovery

## Persistence contract

Each run step is persisted with a stable index, input fingerprint, bounded input/output snapshots, status, attempt number, idempotency key, and external execution identifier. The recovery reader is scoped by both organization ID and run ID.

## Resume rules

- A succeeded step is immutable through the step-recording RPC.
- A failed or pending step may be marked running for a new attempt.
- A tool step must retain its original idempotency key when resumed.
- An external n8n execution ID is retained so the observer can inspect the original execution instead of blindly submitting a duplicate.
- Resume logic must stop at awaiting_approval and must never bypass the approval decision.
- Only the trusted Core service uses the service-role RPCs. User-facing access must go through authenticated, tenant-scoped API authorization.
- Snapshots are bounded to 64 KiB each and must exclude credentials, tokens, and other secrets.

## Current boundary

This change adds durable persistence primitives and tests. It does not yet implement the Core orchestration scheduler, automatic worker recovery, n8n execution polling, or an externally accessible resume endpoint. The migration is not applied to Supabase.
