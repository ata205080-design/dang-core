"""Zero-cost DANG staging: real HTTP boundary and synthetic data; no cloud clients."""
from __future__ import annotations

import asyncio
import base64
import binascii
import json
import os
import re
from contextlib import asynccontextmanager
from hmac import compare_digest
from pathlib import Path
from uuid import UUID

from fastapi import FastAPI, Response
from fastapi.responses import HTMLResponse

from dang.api.v1.customer_chat import router as customer_router
from dang.api.v1.health import router as health_router
from dang.api.v1.live_voice import router as live_router
from dang.core.dependencies import RuntimeDependencies
from dang.audio.live_gateway import LiveGateway
from dang.customer_responder.knowledge import Catalog
from dang.customer_responder.service import CustomerResponder
from dang.integrations.supabase_identity import (
    AuthenticatedOrganizationUser,
    IdentityAuthenticationError,
    IdentityAuthorizationError,
)

ROOT = Path(__file__).resolve().parents[2]


class FixtureIdentity:
    """Synthetic accounts only. No Supabase project or identity provider is contacted."""

    def __init__(self, token: str, org: UUID, customer: UUID):
        self.token, self.org, self.customer = token, org, customer

    async def authenticate_user(self, *, access_token: str) -> UUID:
        if not self.token or not compare_digest(access_token.encode(), self.token.encode()):
            raise IdentityAuthenticationError("Unknown staging account")
        return self.customer

    async def authenticate(self, *, access_token: str, organization_id: UUID):
        actor = await self.authenticate_user(access_token=access_token)
        if organization_id != self.org:
            raise IdentityAuthorizationError("No staging membership")
        return AuthenticatedOrganizationUser(actor, self.org, "operator")


class LoopbackAudio:
    """Synthetic 24 kHz silence, never echoes microphone content."""

    def __init__(self):
        self.messages: asyncio.Queue[dict] = asyncio.Queue(maxsize=4)

    async def send(self, raw):
        message = json.loads(raw)
        if "setup" in message:
            await self.messages.put({"setupComplete": {}})
            return
        audio = message.get("realtimeInput", {}).get("audio")
        if audio:
            try:
                byte_count = len(base64.b64decode(audio["data"], validate=True))
            except (KeyError, binascii.Error):
                raise ValueError("Invalid fixture audio") from None
            blank_audio = b"\0" * (byte_count // 2 * 3 // 2 * 2)
            await self.messages.put({"serverContent": {"modelTurn": {"parts": [{
                "inlineData": {"mimeType": "audio/pcm;rate=24000",
                               "data": base64.b64encode(blank_audio).decode("ascii")},
            }]}}})

    async def recv(self):
        return json.dumps(await self.messages.get())


@asynccontextmanager
async def open_fixture_audio():
    yield LoopbackAudio()


def create_staging_app() -> FastAPI:
    conflict = any(
        name.startswith("DANG_") and name.endswith("_ENABLED")
        and value.strip().lower() not in {"", "false"}
        for name, value in os.environ.items()
    )
    if conflict:
        raise RuntimeError("Disable all DANG production feature flags for fixture staging")

    catalog = Catalog.load(ROOT / "examples/customer-responder/demo-catalog.json")
    business = catalog.businesses[0]
    token = os.environ.get("DANG_STAGING_FIXTURE_TOKEN", "")
    if token and not re.fullmatch(r"[A-Za-z0-9._~-]{32,160}", token):
        raise RuntimeError("Provide a random fixture-only token of at least 32 characters")
    gateway = (
        LiveGateway(open_fixture_audio, allowed_orgs=frozenset({business.organization_id}))
        if token else None
    )
    app = FastAPI(title="DANG Staging", redoc_url=None)
    app.state.runtime = RuntimeDependencies(
        supabase_rest=None, audit_writer=None,
        identity_provider=FixtureIdentity(token, business.organization_id, business.orders[0].customer_id),
        billing_service=None, recovery_batch_runner=None,
        knowledge_runtime=None, knowledge_scheduler=None, agent_core=None,
        operation_worker=None, operation_ledger=None, operation_scheduler=None,
        operation_worker_webhook_key="", conversation_store=None,
        conversation_memory_service=None, workflow_engine=None,
        customer_responder=CustomerResponder(catalog), live_gateway=gateway,
    )
    app.include_router(health_router)
    app.include_router(customer_router)
    if gateway is not None:
        app.include_router(live_router)
    # Demo catalog data is the only public data served by this factory.
    # No settings or credentials from DANG's production deployment are required.
    @app.get("/staging")
    async def status(response: Response):
        response.headers["Cache-Control"] = "no-store"
        return {"environment": "staging", "data": "synthetic", "provider_calls": False,
                "audio_loopback": gateway is not None, "business": business.slug}

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def index():
        return HTMLResponse((ROOT / "deploy/staging/index.html").read_text(encoding="utf-8"),
            headers={
                "Cache-Control": "no-store",
                "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'",
                "X-Content-Type-Options": "nosniff",
            })

    @app.get("/staging-ui.js", include_in_schema=False)
    async def script():
        return Response((ROOT / "deploy/staging/ui.js").read_text(encoding="utf-8"),
                        media_type="application/javascript", headers={"X-Content-Type-Options": "nosniff"})

    return app
