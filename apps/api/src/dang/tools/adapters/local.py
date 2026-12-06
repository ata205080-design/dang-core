from __future__ import annotations

import asyncio
import inspect
import json
from collections.abc import Awaitable, Callable, Mapping
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, ValidationError

from dang.tools.contracts import ExecutorResult


class LocalExecutionContext(BaseModel):
    """Authenticated identity reconstructed by the dispatcher, not by a tool."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    request_id: UUID
    trace_id: UUID
    organization_id: UUID
    user_id: UUID
    role: str


LocalTool = Callable[
    [dict[str, Any], LocalExecutionContext],
    Awaitable[dict[str, Any]],
]


class LocalFunctionExecutor:
    """Execute only explicitly registered async functions; never resolve names dynamically."""

    def __init__(
        self,
        tools: Mapping[str, LocalTool],
        *,
        timeout_seconds: int = 30,
    ) -> None:
        if not tools:
            raise ValueError("At least one local tool must be explicitly registered")
        if not 1 <= timeout_seconds <= 300:
            raise ValueError("Local tool timeout must be between 1 and 300 seconds")
        for tool_id, handler in tools.items():
            if not isinstance(tool_id, str) or not 3 <= len(tool_id) <= 128:
                raise ValueError("Local tool IDs must be between 3 and 128 characters")
            is_async = inspect.iscoroutinefunction(handler) or inspect.iscoroutinefunction(
                getattr(handler, "__call__", None)
            )
            if not callable(handler) or not is_async:
                raise ValueError("Local tools must be explicitly registered async callables")
        self._tools = dict(tools)
        self._timeout_seconds = timeout_seconds

    @staticmethod
    def _parse_payload(
        payload: dict[str, Any],
    ) -> tuple[str, dict[str, Any], LocalExecutionContext]:
        expected_keys = {
            "contract_version",
            "request_id",
            "trace_id",
            "organization_id",
            "actor",
            "tool",
            "input",
            "execution",
        }
        if not isinstance(payload, dict) or set(payload) != expected_keys:
            raise ValueError("Local executor payload does not match the supported contract")
        contract_version = payload.get("contract_version")
        if contract_version not in {"1.0", "1.1", "1.2"}:
            raise ValueError("Local executor payload contract version is unsupported")
        actor = payload.get("actor")
        tool = payload.get("tool")
        arguments = payload.get("input")
        execution = payload.get("execution")
        expected_tool_keys = (
            {"tool_id", "version", "execution_provider", "workflow_id"}
            if contract_version == "1.0"
            else {
                "tool_id",
                "version",
                "execution_provider",
                "workflow_id",
                "execution_target_ref",
            }
        )
        if (
            not isinstance(actor, dict)
            or set(actor) != {"user_id", "role"}
            or not isinstance(tool, dict)
            or set(tool) != expected_tool_keys
            or not isinstance(arguments, dict)
            or not isinstance(execution, dict)
            or set(execution) != {"idempotency_key", "approval_id"}
            or tool.get("execution_provider") != "local"
            or tool.get("workflow_id") is not None
            or (
                contract_version in {"1.1", "1.2"}
                and (
                    not isinstance(tool.get("execution_target_ref"), str)
                    or not tool["execution_target_ref"]
                    or len(tool["execution_target_ref"]) > 128
                )
            )
            or not isinstance(tool.get("tool_id"), str)
            or not isinstance(tool.get("version"), str)
            or not isinstance(actor.get("role"), str)
            or not actor["role"]
            or not isinstance(execution.get("idempotency_key"), str)
            or not 16 <= len(execution["idempotency_key"]) <= 200
        ):
            raise ValueError("Local executor payload fields are invalid")
        try:
            context = LocalExecutionContext(
                request_id=UUID(str(payload["request_id"])),
                trace_id=UUID(str(payload["trace_id"])),
                organization_id=UUID(str(payload["organization_id"])),
                user_id=UUID(str(actor["user_id"])),
                role=actor["role"],
            )
            if execution["approval_id"] is not None:
                UUID(str(execution["approval_id"]))
            json.dumps(arguments, allow_nan=False)
        except (TypeError, ValueError, ValidationError) as exc:
            raise ValueError("Local executor identity or input is invalid") from exc
        handler_key = (
            tool["execution_target_ref"]
            if contract_version in {"1.1", "1.2"}
            else tool["tool_id"]
        )
        return handler_key, arguments, context

    async def execute(self, payload: dict[str, Any]) -> ExecutorResult:
        try:
            handler_key, arguments, context = self._parse_payload(payload)
        except (TypeError, ValueError):
            return ExecutorResult(status="failed", error_code="LOCAL_PAYLOAD_INVALID")

        handler = self._tools.get(handler_key)
        if handler is None:
            return ExecutorResult(status="failed", error_code="LOCAL_TOOL_NOT_REGISTERED")

        try:
            result = await asyncio.wait_for(
                handler(arguments, context),
                timeout=self._timeout_seconds,
            )
        except TimeoutError:
            return ExecutorResult(
                status="accepted",
                message=(
                    "Local execution timed out; reconciliation is required because the side-effect outcome is unknown"
                ),
            )
        except Exception:  # noqa: BLE001
            return ExecutorResult(
                status="accepted",
                message=(
                    "Local execution ended without a definitive outcome; reconciliation is required"
                ),
            )

        if not isinstance(result, dict):
            return ExecutorResult(
                status="accepted",
                message="Local execution returned an invalid result; reconciliation is required",
            )
        try:
            json.dumps(result, allow_nan=False)
        except (TypeError, ValueError):
            return ExecutorResult(
                status="accepted",
                message="Local execution returned a non-JSON result; reconciliation is required",
            )
        return ExecutorResult(status="succeeded", result=result)
