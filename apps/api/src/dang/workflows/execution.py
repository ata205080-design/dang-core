from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from uuid import UUID

from dang.integrations.supabase_identity import (
    IdentityAuthorizationError,
    IdentityProviderUnavailableError,
)
from dang.tools.contracts import ExecutionStatus, ToolExecutionRequest, TrustedExecutionContext
from dang.workflows.definitions import WorkflowNode


WorkflowStepResultStatus = Literal[
    "completed", "failed", "waiting", "unknown_outcome", "quarantined"
]
_MISSING = object()
_OUTPUT_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,511}$")
_ERROR_CODE = re.compile(r"^[A-Z0-9_]{1,96}$")


class WorkflowNodeExecutionError(RuntimeError):
    """Raised when a typed workflow node cannot be executed safely."""


@dataclass(frozen=True, slots=True)
class WorkflowExecutionContext:
    organization_id: UUID
    workflow_run_id: UUID
    node_id: str
    actor_user_id: UUID | None
    actor_role: str | None
    request_id: UUID
    trace_id: UUID
    input_data: dict[str, Any]
    step_outputs: dict[str, dict[str, Any]]
    language: str = "en"
    access_token: str | None = None

    def trusted_tool_context(self) -> TrustedExecutionContext:
        if self.actor_user_id is None or not self.actor_role:
            raise WorkflowNodeExecutionError("WORKFLOW_ACTOR_REQUIRED_FOR_EXECUTION")
        return TrustedExecutionContext(
            request_id=self.request_id,
            trace_id=self.trace_id,
            organization_id=self.organization_id,
            user_id=self.actor_user_id,
            role=self.actor_role,
            permissions=set(),
        )


@dataclass(frozen=True, slots=True)
class WorkflowNodeResult:
    status: WorkflowStepResultStatus
    output: dict[str, Any] | None = None
    output_digest: str | None = None
    output_ref: str | None = None
    error_code: str | None = None
    resume_at: datetime | None = None


def _resolve_reference(path: str, context: WorkflowExecutionContext) -> Any:
    parts = path.split(".")
    if parts[0] == "input":
        value: Any = context.input_data
        remaining = parts[1:]
    elif parts[0] == "steps" and len(parts) >= 2:
        value = context.step_outputs.get(parts[1], _MISSING)
        remaining = parts[2:]
    else:
        raise WorkflowNodeExecutionError("WORKFLOW_REFERENCE_ROOT_INVALID")

    if value is _MISSING:
        raise WorkflowNodeExecutionError("WORKFLOW_REFERENCE_NOT_FOUND")
    for part in remaining:
        if not isinstance(value, dict) or part not in value:
            raise WorkflowNodeExecutionError("WORKFLOW_REFERENCE_NOT_FOUND")
        value = value[part]
    return value


def _resolve_value(value: Any, context: WorkflowExecutionContext) -> Any:
    if isinstance(value, dict):
        if "$ref" in value:
            if set(value) != {"$ref"} or not isinstance(value["$ref"], str):
                raise WorkflowNodeExecutionError("WORKFLOW_REFERENCE_INVALID")
            return _resolve_reference(value["$ref"], context)
        return {key: _resolve_value(child, context) for key, child in value.items()}
    if isinstance(value, list):
        return [_resolve_value(child, context) for child in value]
    return value


def _digest_output(output: dict[str, Any] | None) -> str | None:
    if output is None:
        return None
    try:
        encoded = json.dumps(
            output,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise WorkflowNodeExecutionError("WORKFLOW_OUTPUT_NOT_JSON") from exc
    if len(encoded) > 16_384:
        raise WorkflowNodeExecutionError("WORKFLOW_OUTPUT_TOO_LARGE")
    return hashlib.sha256(encoded).hexdigest()


def _result(
    status: WorkflowStepResultStatus,
    *,
    output: dict[str, Any] | None = None,
    output_ref: str | None = None,
    error_code: str | None = None,
    resume_at: datetime | None = None,
) -> WorkflowNodeResult:
    if output_ref is not None and (
        not isinstance(output_ref, str) or not _OUTPUT_REF.fullmatch(output_ref)
    ):
        raise WorkflowNodeExecutionError("WORKFLOW_OUTPUT_REF_INVALID")
    if error_code is not None and (
        not isinstance(error_code, str) or not _ERROR_CODE.fullmatch(error_code)
    ):
        raise WorkflowNodeExecutionError("WORKFLOW_ERROR_CODE_INVALID")
    if status in {"failed", "unknown_outcome", "quarantined"} and error_code is None:
        raise WorkflowNodeExecutionError("WORKFLOW_ERROR_CODE_REQUIRED")
    if status == "waiting" and resume_at is not None:
        if resume_at.tzinfo is None or resume_at.utcoffset() is None:
            raise WorkflowNodeExecutionError("WORKFLOW_RESUME_TIME_MUST_BE_AWARE")
    return WorkflowNodeResult(
        status=status,
        output=output,
        output_digest=_digest_output(output),
        output_ref=output_ref,
        error_code=error_code,
        resume_at=resume_at,
    )


def _safe_error_code(value: Any, fallback: str) -> str:
    normalized = str(value or fallback).upper().replace("-", "_")
    return normalized if _ERROR_CODE.fullmatch(normalized) else fallback


class WorkflowNodeExecutor:
    """Executes typed nodes through deterministic code and existing AgentCore APIs."""

    def __init__(
        self,
        agent_core: Any | None = None,
        *,
        default_agent_key: str = "default",
        identity_provider: Any | None = None,
    ) -> None:
        self._agent_core = agent_core
        self._default_agent_key = default_agent_key
        self._identity_provider = identity_provider

    async def execute(
        self,
        node: WorkflowNode,
        context: WorkflowExecutionContext,
    ) -> WorkflowNodeResult:
        if node.run_if is not None:
            should_run = _resolve_value(node.run_if, context)
            if not isinstance(should_run, bool):
                raise WorkflowNodeExecutionError("WORKFLOW_RUN_IF_NOT_BOOLEAN")
            if not should_run:
                return _result("completed", output={"skipped": True})
        if node.kind == "condition":
            return self._condition(node, context)
        if node.kind == "transform":
            return self._transform(node, context)
        if node.kind == "wait":
            resume_at = datetime.now(timezone.utc) + timedelta(
                seconds=node.config["delay_seconds"]
            )
            return _result(
                "waiting",
                output={"resume_at": resume_at.isoformat()},
                resume_at=resume_at,
            )
        if node.kind == "terminal":
            if node.config["outcome"] == "success":
                return _result("completed", output={"outcome": "success"})
            return _result(
                "failed",
                output={"outcome": "failure"},
                error_code="WORKFLOW_TERMINAL_FAILURE",
            )
        if node.kind == "agent.run":
            return await self._run_agent(node, context)
        if node.kind == "tool.execute":
            return await self._execute_tool(node, context)
        raise WorkflowNodeExecutionError("WORKFLOW_NODE_KIND_UNSUPPORTED")

    def _condition(
        self,
        node: WorkflowNode,
        context: WorkflowExecutionContext,
    ) -> WorkflowNodeResult:
        operator = node.config["operator"]
        left = _resolve_value(node.config["left"], context)
        if operator == "exists":
            matched = left is not None
        else:
            right = _resolve_value(node.config["right"], context)
            if operator == "eq":
                matched = type(left) is type(right) and left == right
            elif operator == "ne":
                matched = type(left) is not type(right) or left != right
            elif operator == "contains":
                if not isinstance(left, (str, list, dict)):
                    raise WorkflowNodeExecutionError("WORKFLOW_CONDITION_TYPE_INVALID")
                matched = right in left
            elif operator in {"gt", "gte", "lt", "lte"}:
                if (
                    isinstance(left, bool)
                    or isinstance(right, bool)
                    or not isinstance(left, (int, float, str))
                    or not isinstance(right, type(left))
                ):
                    raise WorkflowNodeExecutionError("WORKFLOW_CONDITION_TYPE_INVALID")
                if operator == "gt":
                    matched = left > right
                elif operator == "gte":
                    matched = left >= right
                elif operator == "lt":
                    matched = left < right
                else:
                    matched = left <= right
            else:
                raise WorkflowNodeExecutionError("WORKFLOW_CONDITION_OPERATOR_INVALID")
        return _result(
            "completed",
            output={"matched": matched, "not_matched": not matched},
        )

    def _transform(
        self,
        node: WorkflowNode,
        context: WorkflowExecutionContext,
    ) -> WorkflowNodeResult:
        mapping = node.config["mapping"]
        output = {key: _resolve_value(value, context) for key, value in mapping.items()}
        return _result("completed", output=output)

    async def _resolve_current_trusted_context(
        self,
        context: WorkflowExecutionContext,
    ) -> TrustedExecutionContext:
        """Revalidate active tenant membership immediately before privileged work."""
        if context.actor_user_id is None:
            raise WorkflowNodeExecutionError("WORKFLOW_ACTOR_REQUIRED_FOR_EXECUTION")
        if self._identity_provider is None:
            raise WorkflowNodeExecutionError("WORKFLOW_IDENTITY_PROVIDER_UNAVAILABLE")
        try:
            membership = await self._identity_provider.resolve_active_membership(
                organization_id=context.organization_id,
                user_id=context.actor_user_id,
            )
        except IdentityAuthorizationError as exc:
            raise WorkflowNodeExecutionError("WORKFLOW_ACTOR_MEMBERSHIP_REVOKED") from exc
        except IdentityProviderUnavailableError as exc:
            raise WorkflowNodeExecutionError("WORKFLOW_IDENTITY_VERIFICATION_UNAVAILABLE") from exc
        if (
            membership.organization_id != context.organization_id
            or membership.user_id != context.actor_user_id
            or membership.role not in {"owner", "admin", "manager", "operator", "viewer"}
        ):
            raise WorkflowNodeExecutionError("WORKFLOW_ACTOR_MEMBERSHIP_INVALID")
        return TrustedExecutionContext(
            request_id=context.request_id,
            trace_id=context.trace_id,
            organization_id=context.organization_id,
            user_id=context.actor_user_id,
            role=membership.role,
            permissions=set(),
        )

    async def _run_agent(
        self,
        node: WorkflowNode,
        context: WorkflowExecutionContext,
    ) -> WorkflowNodeResult:
        if self._agent_core is None:
            raise WorkflowNodeExecutionError("WORKFLOW_AGENT_CORE_UNAVAILABLE")
        trusted_context = await self._resolve_current_trusted_context(context)
        if node.config["agent_key"] != self._default_agent_key:
            raise WorkflowNodeExecutionError("WORKFLOW_AGENT_KEY_NOT_REGISTERED")
        if not getattr(self._agent_core, "durable_harness_configured", False):
            raise WorkflowNodeExecutionError("WORKFLOW_AGENT_HARNESS_NOT_DURABLE")
        mapping = _resolve_value(node.config["input_mapping"], context)
        message = mapping.get("message")
        if not isinstance(message, str) or not message.strip() or len(message) > 8000:
            raise WorkflowNodeExecutionError("WORKFLOW_AGENT_MESSAGE_INVALID")
        language = mapping.get("language", context.language)
        classification = mapping.get("data_classification", "internal")
        conversation_context = mapping.get("conversation_context", "")
        if not isinstance(language, str) or not 2 <= len(language) <= 20:
            raise WorkflowNodeExecutionError("WORKFLOW_AGENT_LANGUAGE_INVALID")
        if classification not in {"public", "internal", "confidential", "restricted"}:
            raise WorkflowNodeExecutionError("WORKFLOW_AGENT_CLASSIFICATION_INVALID")
        if not isinstance(conversation_context, str) or len(conversation_context) > 16000:
            raise WorkflowNodeExecutionError("WORKFLOW_AGENT_CONTEXT_INVALID")

        result = await self._agent_core.handle(
            user_request=message,
            context=trusted_context,
            language=language,
            data_classification=classification,
            conversation_context=conversation_context,
            access_token=context.access_token,
        )
        status = getattr(result.status, "value", result.status)
        harness_snapshot = getattr(result, "harness_snapshot", None)
        run_id = getattr(harness_snapshot, "run_id", None)
        if not isinstance(run_id, UUID) or run_id.int == 0:
            raise WorkflowNodeExecutionError("WORKFLOW_AGENT_RUN_NOT_DURABLE")
        output = {
            "status": str(status),
            "response": result.response or "",
            "run_id": str(run_id),
            "plan_id": str(result.plan.plan_id),
        }
        output_ref = f"agent_run:{run_id}"
        if status == "completed":
            return _result("completed", output=output, output_ref=output_ref)
        if status in {"awaiting_approval", "in_progress", "paused", "waiting_for_user"}:
            return _result("waiting", output=output, output_ref=output_ref)
        if status in {"failed", "rejected"}:
            return _result(
                "failed",
                output=output,
                output_ref=output_ref,
                error_code=_safe_error_code(result.error_code, "WORKFLOW_AGENT_FAILED"),
            )
        return _result(
            "failed",
            output=output,
            output_ref=output_ref,
            error_code="WORKFLOW_AGENT_RESULT_INVALID",
        )

    async def _execute_tool(
        self,
        node: WorkflowNode,
        context: WorkflowExecutionContext,
    ) -> WorkflowNodeResult:
        if self._agent_core is None:
            raise WorkflowNodeExecutionError("WORKFLOW_AGENT_CORE_UNAVAILABLE")
        trusted_context = await self._resolve_current_trusted_context(context)
        mapping = _resolve_value(node.config["input_mapping"], context)
        arguments = mapping.get("arguments")
        tool_version = mapping.get("tool_version")
        if not isinstance(arguments, dict):
            raise WorkflowNodeExecutionError("WORKFLOW_TOOL_ARGUMENTS_INVALID")
        if not isinstance(tool_version, str) or not 1 <= len(tool_version) <= 32:
            raise WorkflowNodeExecutionError("WORKFLOW_TOOL_VERSION_INVALID")
        stable_key_material = (
            f"{context.organization_id}:{context.workflow_run_id}:{node.node_id}:tool"
        )
        idempotency_key = hashlib.sha256(stable_key_material.encode("utf-8")).hexdigest()
        request = ToolExecutionRequest(
            tool_id=node.config["tool_id"],
            tool_version=tool_version,
            arguments=arguments,
            idempotency_key=idempotency_key,
        )
        result = await self._agent_core.accept_operation(
            request=request,
            context=trusted_context,
        )
        status = result.status.value
        output = {
            "status": status,
            "operation_id": str(result.operation_id) if result.operation_id else None,
            "approval_id": str(result.approval_id) if result.approval_id else None,
            "error_code": result.error_code,
        }
        output_ref = (
            f"operation:{result.operation_id}"
            if result.operation_id is not None
            else f"approval:{result.approval_id}"
            if result.approval_id is not None
            else None
        )
        if status == ExecutionStatus.SUCCEEDED.value:
            return _result("completed", output=output, output_ref=output_ref)
        if status in {ExecutionStatus.ACCEPTED.value, ExecutionStatus.AWAITING_APPROVAL.value}:
            if output_ref is None:
                return _result(
                    "failed",
                    output=output,
                    error_code="WORKFLOW_OPERATION_REFERENCE_MISSING",
                )
            return _result("waiting", output=output, output_ref=output_ref)
        return _result(
            "failed",
            output=output,
            output_ref=output_ref,
            error_code=_safe_error_code(result.error_code, "WORKFLOW_TOOL_FAILED"),
        )


__all__ = [
    "WorkflowExecutionContext",
    "WorkflowNodeExecutionError",
    "WorkflowNodeExecutor",
    "WorkflowNodeResult",
]
