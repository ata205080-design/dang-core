# ADR: Python-native execution architecture; no low-code automation

- **Date:** 2026-12-01
- **Status:** Accepted
- **Scope:** DANG Core backend only

## Decision

DANG Core is a fully code-based Python backend. Low-code workflow/automation platforms are excluded from the architecture and runtime. There is no optional adapter, provider, webhook relay, observer, configuration namespace, deployment dependency, or fallback path for such platforms.

All orchestration, automation, tool execution, inbound/outbound webhooks, retries, and external API integrations are implemented and owned in this repository as Python modules.

## Target runtime

- **FastAPI (async):** versioned HTTP API, authenticated inbound webhooks, internal service endpoints, dependency injection, lifespan and health/readiness.
- **httpx.AsyncClient:** outbound HTTP/API calls with explicit timeouts, bounded response sizes, redirect restrictions, TLS verification, controlled connection pooling, and egress policy enforcement.
- **Celery + Redis:** durable asynchronous task dispatch, bounded worker concurrency, retry/backoff policy, task routing, and scheduled jobs. Redis is the broker/result-backend infrastructure; task payloads contain identifiers and references, not secrets or unrestricted tenant data.
- **Python tool dispatcher:** provider-neutral registry, schema validation, tenant/actor authorization, risk/approval gates, idempotency, execution fencing, audit events, and typed results.
- **Integration modules:** one isolated Python package per external service, exposing typed async clients and explicit capability contracts. Credentials are resolved server-side from a secret manager/environment allowlist.
- **Persistence:** PostgreSQL/Supabase remains the source of truth for tenants, tool definitions, approvals, operation identity, execution state, audit records, and outbox state. Redis is not the system of record.
- **Background workers:** independently deployable worker processes consume typed tasks, re-check tenant authorization and current policy at execution time, claim fenced leases, and persist outcomes.

## Required security invariants

1. Deny by default; every request and task is tenant- and actor-bound.
2. Never accept arbitrary URLs, hostnames, headers, or secret names from model output or untrusted clients.
3. Use fixed, validated integration targets and server-side secret references; never expose credentials to clients, prompts, logs, or task payloads.
4. Enforce outbound egress policy, DNS/IP validation where applicable, TLS, timeouts, response-size limits, and redirect restrictions.
5. Apply idempotency and fenced leases to side-effecting operations; ambiguous provider outcomes are reconciled, never blindly replayed.
6. Revalidate authorization, approval state, and tool version when a worker begins execution.
7. Sign and timestamp inbound webhooks, enforce replay protection, rate limits, payload limits, and audit every accepted/rejected event.
8. Treat Redis as untrusted transport: authenticate/TLS-protect it, isolate networks, use least-privilege credentials, and avoid storing sensitive payloads.
9. Do not couple AgentCore approval resume to generic worker retry or Durable Run until the separately documented approval and migration gates pass.

## Module boundaries

- `dang/api/v1`: HTTP contracts and authentication dependencies only.
- `dang/core`: domain orchestration, policy, identity, and provider-neutral interfaces.
- `dang/tools`: registry, dispatcher, validation, idempotency, operation ledger, and generic worker contracts.
- `dang/integrations/<provider>`: provider-specific async HTTP clients and typed mappings; no provider logic in core.
- `dang/workers`: Celery app, task definitions, queue routing, schedules, and worker entrypoints.
- `dang/webhooks`: signature verification, replay protection, ingress validation, and dispatch to internal services/tasks.

## Implementation status and gates

This ADR defines the accepted target architecture; it does not claim Celery/Redis workers or every webhook/integration are already implemented. Existing Python API, dispatcher, API/MCP adapters, operation/outbox worker, and persistence components must be audited and migrated incrementally.

Completion requires:
- no references, packages, environment variables, tests, runtime branches, docs, or deployment instructions for excluded low-code automation platforms;
- Celery/Redis configured with authenticated transport and isolated network access;
- async integration clients with security tests;
- worker idempotency, lease fencing, tenant isolation, retries, dead-letter handling, and crash-recovery tests;
- webhook signature/replay/rate-limit tests;
- Python/Ruff and PostgreSQL 17 CI green;
- migration-baseline and approval lifecycle release gates resolved.

No production deployment, production migration, external credential activation, or PR merge is authorized by this ADR.
