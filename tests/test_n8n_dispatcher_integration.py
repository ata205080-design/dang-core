from __future__ import annotations

import json
from uuid import uuid4

import httpx
import pytest

from dang.tools.adapters.n8n import N8nAdapter
from dang.tools.contracts import (
    ExecutionStatus,
    RiskLevel,
    ToolDefinition,
    ToolExecutionRequest,
    TrustedExecutionContext,
)
from dang.tools.dispatcher import ToolDispatcher
from dang.tools.idempotency import InMemoryIdempotencyStore
from dang.tools.registry import InMemoryToolRegistry


SECRET = "test-shared-secret-with-at-least-32-bytes"


class ApprovalStoreFake:
    async def get_valid(self, approval_id):
        return None


@pytest.mark.asyncio
async def test_dispatcher_executes_tool_through_signed_n8n_adapter() -> None:
    received: dict[str, object] = {}

    async def handle(request: httpx.Request) -> httpx.Response:
        received["payload"] = json.loads(await request.aread())
        received["gateway_key"] = request.headers["X-DANG-Gateway-Key"]
        return httpx.Response(
            200,
            json={
                "status": "succeeded",
                "result": {"available": 12},
                "execution_id": "n8n-run-001",
            },
        )

    organization_id = uuid4()
    user_id = uuid4()
    tool = ToolDefinition(
        tool_id="inventory.read",
        version="1.0.0",
        description="Read inventory",
        organization_id=organization_id,
        allowed_roles={"operator"},
        risk_level=RiskLevel.LOW,
        workflow_id="wf-inventory-read",
        input_schema={
            "type": "object",
            "properties": {"warehouse_id": {"type": "string"}},
            "required": ["warehouse_id"],
            "additionalProperties": False,
        },
    )
    adapter = N8nAdapter(
        webhook_url="https://n8n.example/webhook/dang-tool-execute",
        shared_secret=SECRET,
        transport=httpx.MockTransport(handle),
    )
    dispatcher = ToolDispatcher(
        registry=InMemoryToolRegistry([tool]),
        idempotency=InMemoryIdempotencyStore(),
        approvals=ApprovalStoreFake(),
        executor=adapter,
    )
    context = TrustedExecutionContext(
        request_id=uuid4(),
        trace_id=uuid4(),
        organization_id=organization_id,
        user_id=user_id,
        role="operator",
        permissions={"tool:inventory.read:execute"},
    )
    request = ToolExecutionRequest(
        tool_id="inventory.read",
        tool_version="1.0.0",
        arguments={"warehouse_id": "WH-01"},
        idempotency_key="dispatcher-n8n-test-0001",
    )

    result = await dispatcher.dispatch(request, context)

    assert result.status == ExecutionStatus.SUCCEEDED
    assert result.result == {"available": 12}
    assert result.workflow_execution_id == "n8n-run-001"
    assert received["gateway_key"] == SECRET
    payload = received["payload"]
    assert isinstance(payload, dict)
    assert payload["contract_version"] == "1.0"
    assert payload["organization_id"] == str(organization_id)
    assert payload["actor"]["user_id"] == str(user_id)
    assert payload["tool"]["workflow_id"] == "wf-inventory-read"
    assert payload["input"] == {"warehouse_id": "WH-01"}
    assert payload["execution"]["idempotency_key"] == "dispatcher-n8n-test-0001"
