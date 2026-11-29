# Phase 83 — Knowledge Worker Privilege Boundary Audit

Date: 2026-11-29

## Scope

Read-only review of the worker runtime factory, internal batch endpoint, Supabase service-role client, worker queue RPC grants, and lease-fenced chunk persistence. No code or infrastructure was changed.

## Confirmed controls

- The internal endpoint `POST /internal/knowledge/run-batch` is excluded from the public OpenAPI schema and requires `DANG_KNOWLEDGE_WORKER_WEBHOOK_KEY`.
- App startup rejects a configured knowledge worker webhook key shorter than 32 characters.
- Endpoint comparison uses constant-time `compare_digest`; an absent or incorrect key is rejected before `run_batch`.
- The worker uses the server-side Supabase service credential. This is intentionally privileged and must never be exposed to the mobile client.
- The worker-only RPCs `claim_knowledge_ingestion_jobs`, `heartbeat_knowledge_ingestion_job`, `fail_knowledge_ingestion_job`, and `replace_knowledge_document_chunks_from_worker` revoke execute from PUBLIC, anon, and authenticated and grant execute to service_role.
- Claimed object paths are checked in the queue adapter against the exact `organization_id/document_id/` prefix before Storage download.
- Final chunk replacement derives organization/document IDs from the locked job row and requires matching job ID, lease token, processing status, and a live lease. It atomically writes chunks, marks the document ready, and completes the job.
- Storage download has a hard configured byte limit and rejects empty objects; redirects are disabled in the HTTP client.

## Residual operational risks / unverified configuration

- The internal endpoint uses one shared static webhook secret. The repository enforces a minimum length and constant-time comparison, but does not implement key versioning/rotation, per-worker identities, or per-worker scopes. Rotation and delivery must be managed securely by deployment operations.
- The default worker ID is `dang-knowledge-worker`; multiple replicas using the default share the same logical worker label. Lease tokens still fence writes, but distinct deployment worker IDs improve attribution and incident investigation.
- The inspected repository does not establish network-level restriction of the internal endpoint (private ingress, allowlist, mTLS, or gateway policy). Do not assume the path is network-private merely because it is hidden from OpenAPI.
- The checked-in migration defines service-role grants, but the live database migration state was not modified or verified in this phase.
- The actual secret storage, rotation history, API ingress policy, and deployment replica configuration were not inspected here.

## Recommended operational gate

1. Keep the service-role key and worker webhook secret only in server-side secret storage.
2. Restrict the internal endpoint at the ingress/network layer where supported.
3. Use a unique stable worker ID per deployment replica or worker process.
4. Define and test a documented webhook-key rotation procedure with overlap/rollback handling.
5. Verify the live function grants and Storage bucket policies in an isolated environment before enabling the worker in production.
6. Monitor lease-loss/deferred counts, failed jobs, repeated claims, and worker identity in structured logs without logging tokens or file contents.

## Gate

The code-level privilege boundary has multiple sound controls. Deployment-level endpoint exposure, secret lifecycle, live grants, and Storage policies remain unverified. No runtime or production changes were made.
