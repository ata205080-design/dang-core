# DANG native Python backend

This package establishes the native execution plane for DANG. FastAPI owns APIs and webhooks; Python handlers own automation logic; httpx is the outbound integration client; APScheduler is the in-process scheduler.

## Run locally

```bash
cd backend
python -m venv .venv
# activate the virtual environment
pip install -e .
cp .env.example .env
uvicorn app.main:app --reload
```

## Architecture rules

- n8n is optional. Core automations must work when n8n is absent.
- Do not put workflow business logic in n8n. Implement it as typed Python services and handlers.
- Do not trust tenant_id, user_id, role, or department values supplied in request JSON or arbitrary headers. Resolve them from a verified authentication/session layer before enabling tenant-scoped operations.
- Keep provider credentials in server-side secret storage, never in the mobile client or source control.
- Outbound integrations require HTTPS and an explicit host allowlist. Redirects are disabled.
- Webhooks require HMAC-SHA256 over `timestamp.body` using `X-DANG-Timestamp` and `X-DANG-Signature: sha256=<hex>`.
- Webhook request bodies are streamed with a configurable size limit (`WEBHOOK_MAX_BODY_BYTES`, default 1 MiB); oversized requests are rejected before JSON parsing.
- The current webhook verifier enforces timestamp freshness. Add a persistent, tenant-scoped nonce/idempotency store (Postgres/Redis) before production exposure to prevent replay across instances.
- APScheduler is disabled by default. The current MemoryJobStore is development-only; production requires a persistent job store and a single elected scheduler/worker (or an external distributed queue) to prevent duplicate jobs across API replicas.
- Do not expose internal routes publicly without authentication, tenant authorization, rate limits, audit logging, and request-size limits.

## n8n optional module

If enabled later, n8n may call authenticated DANG APIs or receive outbound events. It must not be required for core execution, scheduling, webhook validation, tenant authorization, retries, or audit. The backend remains the source of truth.

## Current implementation boundary

This is a safe foundation, not a production-ready integration catalog. Provider-specific OAuth, tenant membership/RBAC, persistent idempotency, durable queues, audit persistence, and real business adapters must be implemented against the selected database and actual provider credentials before activating business operations.
