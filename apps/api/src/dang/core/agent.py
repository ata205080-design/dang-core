from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass
from typing import Literal

from dang.core.responder import FinalResponseGenerator
from dang.guardrails.engine import GuardrailDecision, GuardrailEngine
from dang.planner.bindings import ArgumentBindingError, get_json_pointer, set_json_pointer
from dang.planner.planner import ExecutionPlan, Planner
from dang.tools.contracts import (
    ExecutionStatus,
    ToolExecutionRequest,
    ToolExecutionResult,
    TrustedExecutionContext,
)
from dang.tools.dispatcher import ToolDispatcher
from dang.tools.registry import ToolRegistry


AgentRunStatus = Literal[
    "completed",
    "awaiting_approval",
    "in_progress",
    "failed",
    "rejected",
]


@dataclass(frozen=True)
class AgentRunResult:
    status: AgentRunStatus
    plan: ExecutionPlan
    guardrails: GuardrailDecision
    step_results: tuple[tuple[str, ToolExecutionResult], ...]
    response: str | None = None
    error_code: str | None = None


class AgentCore:
    """Coordinates planning, live guardrails, tool dispatch and final synthesis."""

    def __init__(
        self,
        *,
        tool_registry: ToolRegistry,
        planner: Planner,
        guardrails: GuardrailEngine,
        dispatcher: ToolDispatcher,
        responder: FinalResponseGenerator,
    ) -> None:
        self._tool_registry = tool_registry
        self._planner = planner
        self._guardrails = guardrails
        self._dispatcher = dispatcher
        self._responder = responder

    async def handle(
        self,
        *,
        user_request: str,
        context: TrustedExecutionContext,
        language: str,
        data_classification: Literal[
            "public", "internal", "confidential", "restricted"
        ] = "internal",
        knowledge_context: str = "",
    ) -> AgentRunResult:
        tools = await self._tool_registry.list_available(context.organization_id)
        plan = await self._planner.plan(
            user_request=user_request,
            tools=tools,
            role=context.role,
            language=language,
            data_classification=data_classification,
            knowledge_context=knowledge_context,
        )
        guardrail_decision = await self._guardrails.evaluate_plan(
            plan=plan,
            context=context,
        )

        results: list[tuple[str, ToolExecutionResult]] = []
        successful_steps: set[str] = set()
        successful_results: dict[str, ToolExecutionResult] = {}
        for step in plan.steps:
            if step.kind == "respond":
                continue
            if any(dependency not in successful_steps for dependency in step.depends_on):
                return AgentRunResult(
                    status="failed",
                    plan=plan,
                    guardrails=guardrail_decision,
                    step_results=tuple(results),
                    error_code="DEPENDENCY_NOT_MET",
                )
            if step.tool is None:
                return AgentRunResult(
                    status="rejected",
                    plan=plan,
                    guardrails=guardrail_decision,
                    step_results=tuple(results),
                    error_code="TOOL_DEFINITION_MISSING",
                )

            resolved_arguments = copy.deepcopy(step.arguments)
            try:
                for binding in step.bindings:
                    source_result = successful_results.get(binding.source_step_id)
                    if source_result is None or source_result.result is None:
                        raise ArgumentBindingError("Binding source result is unavailable")
                    value = get_json_pointer(
                        source_result.result,
                        binding.source_pointer,
                    )
                    set_json_pointer(
                        resolved_arguments,
                        binding.target_pointer,
                        value,
                    )
            except ArgumentBindingError:
                return AgentRunResult(
                    status="failed",
                    plan=plan,
                    guardrails=guardrail_decision,
                    step_results=tuple(results),
                    error_code="ARGUMENT_BINDING_FAILED",
                )

            canonical_input = json.dumps(
                {
                    "organization_id": str(context.organization_id),
                    "request_id": str(context.request_id),
                    "tool_id": step.tool.tool_id,
                    "tool_version": step.tool.version,
                    "arguments": resolved_arguments,
                },
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            )
            idempotency_key = hashlib.sha256(canonical_input.encode("utf-8")).hexdigest()
            execution_request = ToolExecutionRequest(
                tool_id=step.tool.tool_id,
                tool_version=step.tool.version,
                arguments=resolved_arguments,
                idempotency_key=idempotency_key,
            )
            result = await self._dispatcher.dispatch(execution_request, context)
            results.append((step.step_id, result))

            if result.status == ExecutionStatus.SUCCEEDED:
                successful_steps.add(step.step_id)
                successful_results[step.step_id] = result
                continue
            if result.status == ExecutionStatus.AWAITING_APPROVAL:
                return AgentRunResult(
                    status="awaiting_approval",
                    plan=plan,
                    guardrails=guardrail_decision,
                    step_results=tuple(results),
                )
            if result.status == ExecutionStatus.ACCEPTED:
                return AgentRunResult(
                    status="in_progress",
                    plan=plan,
                    guardrails=guardrail_decision,
                    step_results=tuple(results),
                )
            return AgentRunResult(
                status=(
                    "rejected"
                    if result.status == ExecutionStatus.REJECTED
                    else "failed"
                ),
                plan=plan,
                guardrails=guardrail_decision,
                step_results=tuple(results),
                error_code=result.error_code,
            )

        response = await self._responder.generate(
            user_request=user_request,
            language=language,
            data_classification=data_classification,
            knowledge_context=knowledge_context,
            plan_goal=plan.goal,
            response_instructions=plan.final_response_instructions,
            execution_results=[
                {
                    "step_id": step_id,
                    "status": result.status.value,
                    "result": result.result,
                    "error_code": result.error_code,
                    "message": result.message,
                }
                for step_id, result in results
            ],
        )
        return AgentRunResult(
            status="completed",
            plan=plan,
            guardrails=guardrail_decision,
            step_results=tuple(results),
            response=response,
        )
