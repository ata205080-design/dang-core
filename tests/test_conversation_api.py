from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI

from dang.app import create_app
from dang.conversations.contracts import ConversationContext
from dang.conversations.store import (
    ConversationAccessError,
    ConversationIdempotencyConflict,
)
from dang.integrations.supabase_identity import AuthenticatedOrganizationUser


class IdentityFake:
    def __init__(self, result):
        self.result = result
        self.calls = []

    async def authenticate(self, *, access_token, organization_id):
        self.calls.append((access_token, organization_id))
        return self.result


class ConversationStoreFake:
    def __init__(self, context=None, error=None):
        self.context = context
        self.error = error
        self.calls = []

    async def create_conversation(self, **kwargs):
        self.calls.append(("create", kwargs))
        if self.error:
            raise self.error
        return self.context.conversation_id

    async def append_message(self, **kwargs):
        self.calls.append(("append", kwargs))
        return uuid4()

    async def load_context(self, **kwargs):
        self.calls.append(("load", kwargs))
        if self.error:
            raise self.error
        return self.context


class AgentCoreFake:
    def __init__(self):
        self.calls = []

    async def handle(self, **kwargs):
        self.calls.append(kwargs)

        class Plan:
            plan_id = uuid4()

        class Guardrails:
            status = "allowed"

        class Result:
            status = "completed"
            plan = Plan()
            guardrails = Guardrails()
            response = "Done"
            error_code = None
            step_results = ()
            knowledge_sources = ()

        return Result()


def make_context(conversation_id, organization_id):
    return ConversationContext(
        conversation_id=conversation_id,
        organization_id=organization_id,
        summary="Earlier conversation summary",
        version=3,
        messages=(),
    )


async def make_client(app: FastAPI):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    )


@pytest.mark.asyncio
async def test_agent_api_persists_conversation_and_passes_history_separately():
    organization_id, user_id = uuid4(), uuid4()
    conversation_id, request_id = uuid4(), uuid4()
    identity = IdentityFake(
        AuthenticatedOrganizationUser(
            user_id=user_id,
            organization_id=organization_id,
            role="manager",
        )
    )
    conversation_context = make_context(conversation_id, organization_id)
    store = ConversationStoreFake(conversation_context)
    core = AgentCoreFake()
    app = create_app(
        supabase_client=object(),
        agent_core=core,
        identity_provider=identity,
        conversation_store=store,
    )

    async with await make_client(app) as client:
        response = await client.post(
            "/v1/agent/run",
            headers={"Authorization": "Bearer user-token"},
            json={
                "organization_id": str(organization_id),
                "message": "Continue our policy discussion",
                "language": "en",
                "request_id": str(request_id),
            },
        )

    assert response.status_code == 200
    assert response.json()["conversation_id"] == str(conversation_id)
    assert response.json()["request_id"] == str(request_id)
    assert core.calls[0]["context"].request_id == request_id
    assert "Earlier conversation summary" in core.calls[0]["conversation_context"]
    assert store.calls[0][0] == "create"
    assert store.calls[0][1]["request_id"] == request_id
    assert store.calls[1][0] == "append"
    assert store.calls[1][1]["role"] == "user"
    assert store.calls[1][1]["request_id"] == request_id
    assert store.calls[2][0] == "load"
    assert store.calls[3][0] == "append"
    assert store.calls[3][1]["role"] == "assistant"
    assert store.calls[3][1]["request_id"] == request_id


@pytest.mark.asyncio
async def test_agent_api_returns_conflict_when_request_id_payload_changes():
    organization_id, user_id = uuid4(), uuid4()
    request_id = uuid4()
    identity = IdentityFake(
        AuthenticatedOrganizationUser(
            user_id=user_id,
            organization_id=organization_id,
            role="manager",
        )
    )
    store = ConversationStoreFake(
        error=ConversationIdempotencyConflict("request payload changed")
    )
    core = AgentCoreFake()
    app = create_app(
        supabase_client=object(),
        agent_core=core,
        identity_provider=identity,
        conversation_store=store,
    )

    async with await make_client(app) as client:
        response = await client.post(
            "/v1/agent/run",
            headers={"Authorization": "Bearer user-token"},
            json={
                "organization_id": str(organization_id),
                "message": "Changed payload",
                "request_id": str(request_id),
            },
        )

    assert response.status_code == 409
    assert core.calls == []
    assert store.calls[0][0] == "create"


@pytest.mark.asyncio
async def test_agent_api_rejects_conversation_not_owned_by_authenticated_user():
    organization_id, user_id = uuid4(), uuid4()
    identity = IdentityFake(
        AuthenticatedOrganizationUser(
            user_id=user_id,
            organization_id=organization_id,
            role="manager",
        )
    )
    store = ConversationStoreFake(
        context=None,
        error=ConversationAccessError("not owned"),
    )
    core = AgentCoreFake()
    app = create_app(
        supabase_client=object(),
        agent_core=core,
        identity_provider=identity,
        conversation_store=store,
    )

    async with await make_client(app) as client:
        response = await client.post(
            "/v1/agent/run",
            headers={"Authorization": "Bearer user-token"},
            json={
                "organization_id": str(organization_id),
                "conversation_id": str(uuid4()),
                "message": "Read another user's conversation",
            },
        )

    assert response.status_code == 404
    assert core.calls == []
    assert [call[0] for call in store.calls] == ["load"]


@pytest.mark.asyncio
async def test_agent_api_rejects_conversation_fields_when_memory_is_not_configured():
    organization_id, user_id = uuid4(), uuid4()
    identity = IdentityFake(
        AuthenticatedOrganizationUser(
            user_id=user_id,
            organization_id=organization_id,
            role="manager",
        )
    )
    core = AgentCoreFake()
    app = create_app(
        supabase_client=object(),
        agent_core=core,
        identity_provider=identity,
    )

    async with await make_client(app) as client:
        response = await client.post(
            "/v1/agent/run",
            headers={"Authorization": "Bearer user-token"},
            json={
                "organization_id": str(organization_id),
                "conversation_id": str(uuid4()),
                "message": "Continue",
            },
        )

    assert response.status_code == 503
    assert core.calls == []


def test_app_builds_conversation_memory_around_the_shared_store(monkeypatch):
    import dang.app as app_module

    organization_id, user_id = uuid4(), uuid4()
    context = make_context(uuid4(), organization_id)
    store = ConversationStoreFake(context)
    captured = {}

    class MemoryServiceFake:
        pass

    memory_service = MemoryServiceFake()

    def build_memory_service(*, store):
        captured["store"] = store
        return memory_service

    monkeypatch.setenv("DANG_CONVERSATION_MEMORY_ENABLED", "true")
    monkeypatch.setattr(
        app_module,
        "build_conversation_memory_service",
        build_memory_service,
    )

    app = create_app(
        supabase_client=object(),
        agent_core=AgentCoreFake(),
        identity_provider=IdentityFake(
            AuthenticatedOrganizationUser(
                user_id=user_id,
                organization_id=organization_id,
                role="manager",
            )
        ),
        conversation_store=store,
    )

    assert captured["store"] is store
    assert app.state.runtime.conversation_store is store
    assert app.state.runtime.conversation_memory_service is memory_service
