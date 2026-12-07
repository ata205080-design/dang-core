import asyncio
from uuid import uuid4

import pytest

from dang.tools.adapters.local import LocalExecutionContext, LocalFunctionExecutor


def make_payload(*, tool_id="inventory.read", provider="local"):
    return {
        "contract_version": "1.2",
        "request_id": str(uuid4()),
        "trace_id": str(uuid4()),
        "organization_id": str(uuid4()),
        "actor": {"user_id": str(uuid4()), "role": "operator"},
        "tool": {
            "tool_id": tool_id,
            "version": "1.0.0",
            "execution_provider": provider,
            "execution_target_ref": "local.inventory.read",
        },
        "input": {"warehouse_id": "WH-1"},
        "execution": {"idempotency_key": "local-executor-test-0001", "approval_id": None},
    }


@pytest.mark.asyncio
async def test_local_executor_calls_only_explicitly_registered_tool():
    observed = {}

    async def read_inventory(arguments, context):
        observed["arguments"] = arguments
        observed["context"] = context
        return {"available": 7}

    executor = LocalFunctionExecutor({"local.inventory.read": read_inventory})
    result = await executor.execute(make_payload())

    assert result.status == "succeeded"
    assert result.result == {"available": 7}
    assert observed["arguments"] == {"warehouse_id": "WH-1"}
    assert isinstance(observed["context"], LocalExecutionContext)
    assert observed["context"].role == "operator"


@pytest.mark.asyncio
async def test_local_executor_resolves_new_contract_only_by_allowlisted_target_ref():
    observed = {}

    async def read_inventory(arguments, context):
        observed["arguments"] = arguments
        return {"available": 9}

    payload = make_payload()
    payload["contract_version"] = "1.1"
    payload["tool"]["execution_target_ref"] = "local.inventory.read"
    executor = LocalFunctionExecutor({"local.inventory.read": read_inventory})

    result = await executor.execute(payload)

    assert result.status == "succeeded"
    assert result.result == {"available": 9}
    assert observed["arguments"] == {"warehouse_id": "WH-1"}


@pytest.mark.asyncio
async def test_local_executor_accepts_durable_v1_2_provider_target_payload():
    async def read_inventory(arguments, context):
        return {"available": 11}

    payload = make_payload()
    payload["contract_version"] = "1.2"
    payload["tool"]["execution_target_ref"] = "local.inventory.read"
    executor = LocalFunctionExecutor({"local.inventory.read": read_inventory})

    result = await executor.execute(payload)

    assert result.status == "succeeded"
    assert result.result == {"available": 11}


@pytest.mark.asyncio
async def test_local_executor_does_not_fallback_to_tool_id_for_unregistered_target_ref():
    async def read_inventory(arguments, context):
        return {"available": 9}

    payload = make_payload()
    payload["contract_version"] = "1.1"
    payload["tool"]["execution_target_ref"] = "local.inventory.v2"
    executor = LocalFunctionExecutor({"inventory.read": read_inventory})

    result = await executor.execute(payload)

    assert result.status == "failed"
    assert result.error_code == "LOCAL_TOOL_NOT_REGISTERED"


@pytest.mark.asyncio
async def test_local_executor_rejects_unregistered_tool_without_dynamic_resolution():
    async def read_inventory(arguments, context):
        return {"available": 7}

    executor = LocalFunctionExecutor({"inventory.read": read_inventory})

    result = await executor.execute(make_payload(tool_id="system.execute"))

    assert result.status == "failed"
    assert result.error_code == "LOCAL_TOOL_NOT_REGISTERED"


@pytest.mark.asyncio
async def test_local_executor_rejects_non_local_or_malformed_payload():
    async def handler(arguments, context):
        return {"ok": True}

    executor = LocalFunctionExecutor({"inventory.read": handler})

    wrong_provider = await executor.execute(make_payload(provider="api"))
    malformed = make_payload()
    malformed["actor"]["role"] = ""

    assert wrong_provider.error_code == "LOCAL_PAYLOAD_INVALID"
    malformed_result = await executor.execute(malformed)
    assert malformed_result.error_code == "LOCAL_PAYLOAD_INVALID"


@pytest.mark.asyncio
async def test_local_executor_bounds_execution_time():
    async def slow_tool(arguments, context):
        await asyncio.sleep(0.05)
        return {"ok": True}

    executor = LocalFunctionExecutor({"local.inventory.read": slow_tool}, timeout_seconds=1)
    executor._timeout_seconds = 0.001

    result = await executor.execute(make_payload())

    assert result.status == "accepted"
    assert "reconciliation is required" in result.message


@pytest.mark.asyncio
async def test_local_executor_rejects_non_json_output():
    async def invalid_tool(arguments, context):
        return {"quantity": float("nan")}

    executor = LocalFunctionExecutor({"local.inventory.read": invalid_tool})

    result = await executor.execute(make_payload())

    assert result.status == "accepted"
    assert "reconciliation is required" in result.message



@pytest.mark.asyncio
async def test_local_executor_keeps_handler_exceptions_ambiguous():
    async def side_effect_then_error(arguments, context):
        raise RuntimeError("internal detail must not be exposed")

    executor = LocalFunctionExecutor({"local.inventory.read": side_effect_then_error})

    result = await executor.execute(make_payload())

    assert result.status == "accepted"
    assert "reconciliation is required" in result.message
    assert "internal detail" not in result.message


def test_local_executor_requires_explicit_async_allowlist():
    with pytest.raises(ValueError, match="explicitly registered async"):
        LocalFunctionExecutor({"inventory.read": lambda *_: {"available": 1}})

    with pytest.raises(ValueError, match="explicitly registered"):
        LocalFunctionExecutor({})
