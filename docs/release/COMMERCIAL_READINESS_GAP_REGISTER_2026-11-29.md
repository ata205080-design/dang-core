# DANG Core — Commercial Readiness Gap Register

Date: 2026-12-01
Status: Not release-ready. This register reflects the active Python-native backend direction and the verified evidence available on this branch.

## Architecture decision

DANG Core is a code-based Python backend. FastAPI handles asynchronous API and webhook ingress; HTTPX handles bounded external API/MCP calls; explicit Python callables handle local tools; Celery workers use Redis as a broker; PostgreSQL/Supabase remains the durable source of truth. No low-code orchestration runtime is part of the product architecture.

## Implemented foundations

- Tenant-scoped tool registry and explicit local/API/MCP execution routing.
- Strict tool contracts, approval validation, idempotency fingerprints, and provider-target binding.
- Operation ledger/outbox, worker lease fencing, retry/reconciliation foundations, and durable run SQL contracts.
- Knowledge ingestion/retrieval, conversation memory, billing, and account-deletion foundations.
- Squid egress proxy configuration and native runtime test workflow.
- Python-native architecture decision and target-tree alignment documents.

## Release blockers

1. **Historical migration source recovery:** seven canonical baseline SQL files are missing. Recover exact originals byte-for-byte; do not reconstruct them from snapshots. Strict baseline gate blocks release/deployment and canonical migrations.
2. **Approval resume lifecycle:** AgentCore does not yet persist and restore the full pending plan, approval ID, approved execution snapshot, original idempotency identity, and fencing state through a dedicated approval-resume gate. Generic Durable Run resume must not process pending approvals.
3. **Python quality:** the most recent completed run before the latest documentation and fixture corrections reported 1,076 passed and 2 failed; those two fixture errors were corrected afterward. A successful run for the current head is still required. Ruff findings must be fixed without suppressions.
4. **Egress verification:** Squid runtime and proxy policy must pass on the current head. The application attestation must remain false until connection-time destination enforcement is verified in the deployed network.
5. **Celery worker lifecycle:** verify real task definitions, routing, tenant-aware claims, idempotency, retries, outbox integration, and a separately configured Render worker service. Redis is only the broker.
6. **Tenant integration lifecycle:** self-service connection CRUD, managed credential encryption/rotation, OAuth lifecycle, and webhook signature management remain incomplete.
7. **Recovery verification:** provider-neutral execution observation and business-effect verification need production-grade implementations and tests.

## Evidence policy

- Do not report a phase as complete based on a document or source file alone.
- Require current-head CI evidence for Python quality, PostgreSQL 17 contracts, and Squid runtime.
- Keep PR #7 open, Draft, and unmerged until explicit approval.
- Do not deploy, run canonical migrations, alter production data, or enable live integrations without explicit approval.
- Preserve the canonical Supabase project and recover its historical migration sources before any schema operation.
