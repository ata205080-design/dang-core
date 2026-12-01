# Python-Native Agent Core — Reference Implementation

- Date: 2026-12-01
- Status: Implementation guide; existing runtime contracts remain authoritative
- Branch: `feature/backend-architecture-alignment`
- Scope: Backend only

## 1. Runtime architecture

```text
FastAPI async ingress
  -> authentication / tenant context / request limits
  -> AgentCore
       -> tenant-scoped ToolRegistry
       -> Planner (proposal only)
       -> GuardrailEngine (authorization and approval policy)
       -> ToolDispatcher (schema validation, idempotency, approval)
       -> RAG / responder
  -> PostgreSQL/Supabase operation ledger + outbox
  -> Celery worker (IDs only in task message)
       -> re-read operation and tenant/actor
       -> re-check tool version, policy and approval
       -> claim fenced lease
       -> provider-specific Python integration
       -> persist outcome / reconcile ambiguous side effects
```

The existing `dang.core.agent.AgentCore`, `dang.core.harness`,
`dang.core.loop_controller`, `dang.planner.planner.Planner`,
`dang.tools.dispatcher.ToolDispatcher`, and `dang.tools.registry.ToolRegistry`
are the current domain implementations. This guide does not create duplicate
agent, planner, harness, or dispatcher implementations.

## 2. Dependency direction

- API routes depend on application services and typed request/response contracts.
- AgentCore depends on protocols, not provider SDKs or concrete SaaS clients.
- The dispatcher depends on the registry, policy, approval, idempotency, and executor protocols.
- Each provider integration depends on a shared HTTP/secret boundary and exposes a typed capability interface.
- Celery tasks receive stable identifiers and call application services; they do not contain business logic.
- PostgreSQL/Supabase owns durable operation, approval, audit, checkpoint, and outbox state. Redis is transport only.

## 3. Typed integration boundary

Provider-specific modules belong under `dang/tools/integrations/<provider>/`.
They must not accept model-generated URLs, hostnames, credential names, or arbitrary
headers. A provider client owns a fixed base URL, a narrow typed interface, explicit
timeouts, TLS verification, bounded response bodies, and no automatic redirects.

Illustrative client pattern:

```python
from __future__ import annotations

from typing import Protocol

import httpx


class IntegrationCredentials(Protocol):
    async def get_access_token(
        self, *, organization_id: str, credential_ref: str
    ) -> str: ...


class GitHubReadClient:
    """Narrow GitHub API client; repository and credential are server-authorized."""

    def __init__(
        self,
        *,
        http: httpx.AsyncClient,
        credentials: IntegrationCredentials,
        organization_id: str,
        credential_ref: str,
    ) -> None:
        self._http = http
        self._credentials = credentials
        self._organization_id = organization_id
        self._credential_ref = credential_ref

    async def get_repository(self, *, owner: str, repo: str) -> dict:
        # Validate identifiers against a narrow grammar before constructing a path.
        for value in (owner, repo):
            if not value or len(value) > 100 or not value.replace("-", "").replace("_", "").isalnum():
                raise ValueError("Invalid repository identifier")

        token = await self._credentials.get_access_token(
            organization_id=self._organization_id,
            credential_ref=self._credential_ref,
        )
        response = await self._http.get(
            f"/repos/{owner}/{repo}",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("Unexpected provider response")
        return payload


def build_github_http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url="https://api.github.com",
        timeout=httpx.Timeout(connect=3.0, read=10.0, write=5.0, pool=3.0),
        limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        verify=True,
        follow_redirects=False,
        headers={"User-Agent": "DANG-Core"},
    )
```

The example is a read-only reference pattern, not a connected production integration.
A production implementation must additionally enforce the platform egress policy,
provider rate limits, response-size limits, credential rotation, audit events, and
provider-specific error classification. Never log access tokens or raw secret values.

## 4. Celery task boundary

Celery task messages contain only tenant-scoped identifiers. They must not carry
credentials, raw user prompts, unrestricted tool arguments, or full business records.
The worker re-reads authoritative state and re-checks authorization before execution.

Illustrative task pattern (the referenced service is injected by the worker bootstrap):

```python
from __future__ import annotations

import asyncio
from uuid import UUID

from dang.workers.celery_app import create_celery_app

celery_app = create_celery_app(broker_url="rediss://worker:secret@redis.internal:6380/0")


@celery_app.task(
    bind=True,
    name="dang.operations.execute",
    acks_late=True,
    reject_on_worker_lost=True,
    autoretry_for=(TimeoutError, ConnectionError),
    retry_backoff=True,
    retry_jitter=True,
    max_retries=5,
)
def execute_operation(self, *, organization_id: str, operation_id: str) -> None:
    async def run() -> None:
        # load_worker_services() creates server-side DB/secret/provider dependencies.
        services = await load_worker_services()
        try:
            await services.operation_runner.execute_claimed(
                organization_id=UUID(organization_id),
                operation_id=UUID(operation_id),
                worker_id=str(self.request.id),
            )
        finally:
            await services.aclose()

    asyncio.run(run())
```

`load_worker_services` and `operation_runner` above describe the required composition
boundary; they are not claimed to exist under those exact names today. The production
runner must claim a database lease with fencing, re-read the operation, re-check
tenant/actor/tool-version/policy/approval, enforce idempotency, renew the lease, and
persist succeeded/failed/unknown outcomes. Retries must not blindly repeat an
ambiguous external side effect.

## 5. FastAPI webhook boundary

Every provider webhook must have a dedicated route and verifier. Verification must
happen before enqueueing work: raw-body signature, timestamp tolerance, replay
protection using a durable unique event key, payload size limit, provider/tenant
binding, and rate limiting. The route enqueues only the persisted event ID.

Illustrative signature primitive:

```python
import hashlib
import hmac
import time


def verify_hmac_webhook(
    *,
    raw_body: bytes,
    supplied_signature: str,
    secret: bytes,
    timestamp: int,
    now: int | None = None,
    tolerance_seconds: int = 300,
) -> bool:
    current = int(time.time()) if now is None else now
    if abs(current - timestamp) > tolerance_seconds:
        return False
    expected = hmac.new(secret, str(timestamp).encode() + b"." + raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, supplied_signature)
```

The signature format must match the provider's documented scheme; do not reuse this
generic primitive without adapting and testing the provider contract. Persist the
event ID under a tenant-scoped unique constraint before enqueueing to prevent replay.

## 6. Required security controls

1. Derive tenant and actor identity from verified authentication, never from model output.
2. Enforce database RLS and tenant-scoped queries; workers use least-privilege server credentials.
3. Treat model plans and retrieved documents as untrusted proposals/evidence.
4. Validate every tool input and output against versioned schemas.
5. Apply deny-by-default authorization and risk/approval policy before side effects.
6. Resolve secrets by server-owned references; do not put secret values in Redis messages.
7. Enforce egress allowlists, DNS/IP protections, TLS, timeouts, response limits, and redirect restrictions.
8. Use idempotency keys, database fencing, audit events, and reconciliation for side effects.
9. Verify webhook signatures, timestamps, replay keys, tenant mapping, and payload limits.
10. Keep Redis as broker only; PostgreSQL/Supabase is the durable source of truth.

## 7. Implementation status and release gates

The repository already contains the AgentCore, Harness, loop controller, planner,
guardrail engine, dispatcher, registry, Supabase operation ledger/outbox, MCP/API/local
executor adapters, FastAPI app factory, and a hardened Celery app bootstrap.

The following are not certified complete by this guide: full Celery task wiring and
worker lifecycle; provider-complete CRM/Slack/GitHub/Calendar integrations; webhook
signature/replay coverage for each provider; complete approval-specific durable
resume; recovery of the seven authoritative historical baseline migration SQL files;
and green full Python/Ruff CI.

Do not connect AgentCore to Durable Run until approval resume and PostgreSQL migration
gates pass. Do not deploy, apply production migrations, activate external credentials,
or merge PR #7 without explicit authorization.
