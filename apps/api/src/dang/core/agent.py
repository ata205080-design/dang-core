from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import UUID, uuid4

from jsonschema import ValidationError as JsonSchemaValidationError, validate

from dang.core.responder import FinalResponseGenerator
from dang.guardrails.engine import GuardrailDecision, GuardrailDenied, GuardrailEngine
from dang.knowledge.contracts import KnowledgeRetrievalError, KnowledgeSearchResult
from dang.planner.bindings import ArgumentBindingError, get_json_pointer, set_json_pointer
from dang.planner.planner import ExecutionPlan, Planner
from dang.providers.contracts import ProviderUsageContext, ProviderUsageEvent
from dang.tools.contracts import (
    ExecutionStatus,
    RiskLevel,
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


class KnowledgeSearchService(Protocol):
    async def search(
        self,
        *,
        organization_id,
        query: str,
        limit: int,
        document_id=None,
        access_token: str | None = None,
    ) -> KnowledgeSearchResult: ...


@dataclass(frozen=True)
class KnowledgeSourceReference:
    document_id: UUID
    chunk_id: UUID
    score: float


@dataclass(frozen=True)
class AgentRunResult:
    status: AgentRunStatus
    plan: ExecutionPlan
    guardrails: GuardrailDecision
    step_results: tuple[tuple[str, ToolExecutionResult], ...]
    response: str | None = None
    error_code: str | None = None
    knowledge_sources: tuple[KnowledgeSourceReference, ...] = ()
    approval_id: UUID | None = None
    usage_events: tuple[ProviderUsageEvent, ...] = ()


class AgentCore:
    """Coordinates tenant context, RAG, planning, guardrails, dispatch and synthesis."""

    def __init__(
        self,
        *,
        tool_registry: ToolRegistry,
        planner: Planner,
        guardrails: GuardrailEngine,
        dispatcher: ToolDispatcher,
        responder: FinalResponseGenerator,
        knowledge_search: KnowledgeSearchService | None = None,
        max_knowledge_hits: int = 8,
        max_knowledge_context_chars: int = 16000,
    ) -> None:
        if not 1 <= max_knowledge_hits <= 20:
            raise ValueError("Knowledge hit limit must be between 1 and 20")
        if not 1000 <= max_knowledge_context_chars <= 32000:
            raise ValueError("Knowledge context limit must be between 1000 and 32000 characters")
        self._tool_registry = tool_registry
        self._planner = planner
        self._guardrails = guardrails
        self._dispatcher = dispatcher
        self._responder = responder
        self._knowledge_search = knowledge_search
        self._max_knowledge_hits = max_knowledge_hits
        self._max_knowledge_context_chars = max_knowledge_context_chars

    async def resume_approved(
        self, *, approval_id: UUID, context: TrustedExecutionContext
    ) -> ToolExecutionResult:
        """Resume a previously approved immutable tool execution without replanning."""
        return await self._dispatcher.resume_approved(
            approval_id=approval_id,
            context=context,
        )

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
        conversation_context: str = "",
        access_token: str | None = None,
    ) -> AgentRunResult:
        tools = await self._tool_registry.list_available(context.organization_id)
        effective_permissions = set(context.permissions)
        effective_permissions.update(
            f"tool:{tool.tool_id}:execute"
            for tool in tools
            if context.role in tool.allowed_roles
        )
        trusted_context = context.model_copy(
            update={"permissions": effective_permissions}
        )

        knowledge_sources: tuple[KnowledgeSourceReference, ...] = ()
        if self._knowledge_search is not None:
            search_result = await self._knowledge_search.search(
                organization_id=trusted_context.organization_id,
                query=user_request,
                limit=self._max_knowledge_hits,
                access_token=access_token,
            )
            if any(
                hit.organization_id != trusted_context.organization_id
                for hit in search_result.hits
            ):
                raise KnowledgeRetrievalError(
                    "Knowledge retrieval returned data outside the active organization"
                )
            base_context = knowledge_context.strip()[: self._max_knowledge_context_chars]
            remaining_chars = self._max_knowledge_context_chars - len(base_context)
            retrieved_blocks: list[str] = []
            source_references: list[KnowledgeSourceReference] = []
            for hit in search_result.hits:
                separator = "\n\n" if base_context or retrieved_blocks else ""
                source_header = f"[Document {hit.document_id} | Chunk {hit.chunk_id}]\n"
                source_block = f"{source_header}{hit.content}"
                required_chars = len(separator) + len(source_block)
                if required_chars > remaining_chars:
                    continue
                retrieved_blocks.append(source_block)
                source_references.append(
                    KnowledgeSourceReference(
                        document_id=hit.document_id,
                        chunk_id=hit.chunk_id,
                        score=hit.score,
                    )
                )
                remaining_chars -= required_chars
            knowledge_context = "\n\n".join(
                part for part in (base_context, *retrieved_blocks) if part
            )
            knowledge_sources = tuple(source_references)

        usage_events: list[ProviderUsageEvent] = []
        planning_usage_context = ProviderUsageContext(
            organization_id=trusted_context.organization_id,
            user_id=trusted_context.user_id,
            request_id=trusted_context.request_id,
            call_id=uuid4(),
            call_purpose="planning",
        )
        plan = await self._planner.plan(
            user_request=user_request,
            tools=tools,
            role=trusted_context.role,
            language=language,
            data_classification=data_classification,
            knowledge_context=knowledge_context,
            conversation_context=conversation_context,
            usage_context=planning_usage_context,
            usage_events=usage_events,
        )
        guardrail_decision = await self._guardrails.evaluate_plan(
            plan=plan,
            context=trusted_context,
        )
        if guardrail_decision.plan_id != plan.plan_id:
            raise GuardrailDenied("Guardrail decision does not belong to the current plan")
        if len(guardrail_decision.steps) != len(plan.steps):
            raise GuardrailDenied("Guardrail decision does not cover every planned step")
        for planned_step, guarded_step in zip(
            plan.steps, guardrail_decision.steps, strict=True
        ):
            expected_tool_id = (
                planned_step.tool.tool_id
                if planned_step.kind == "tool" and planned_step.tool is not None
                else None
            )
            if (
                guarded_step.step_id != planned_step.step_id
                or guarded_step.tool_id != expected_tool_id
            ):
                raise GuardrailDenied("Guardrail decision does not match the current plan")
            tool_requires_approval = (
                planned_step.tool is not None
                and (
                    planned_step.tool.approval_required
                    or planned_step.tool.risk_level in {RiskLevel.HIGH, RiskLevel.CRITICAL}
                )
            )
            if tool_requires_approval and not guarded_step.approval_required:
                raise GuardrailDenied(
                    "Guardrail decision cannot downgrade a tool's mandatory approval requirement"
                )
        has_approval_step = any(
            guarded_step.approval_required for guarded_step in guardrail_decision.steps
        )
        expected_guardrail_status = (
            "approval_required" if has_approval_step else "allowed"
        )
        if guardrail_decision.status != expected_guardrail_status:
            raise GuardrailDenied("Guardrail decision status is inconsistent with its steps")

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
                    knowledge_sources=knowledge_sources,
                    usage_events=tuple(usage_events),
                    error_code="DEPENDENCY_NOT_MET",
                )
            if step.tool is None:
                return AgentRunResult(
                    status="rejected",
                    plan=plan,
                    guardrails=guardrail_decision,
                    step_results=tuple(results),
                    knowledge_sources=knowledge_sources,
                    usage_events=tuple(usage_events),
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
                    knowledge_sources=knowledge_sources,
                    usage_events=tuple(usage_events),
                    error_code="ARGUMENT_BINDING_FAILED",
                )

            canonical_input = json.dumps(
                {
                    "organization_id": str(trusted_context.organization_id),
                    "request_id": str(trusted_context.request_id),
                    "step_id": step.step_id,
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
            result = await self._dispatcher.dispatch(execution_request, trusted_context)
            if result.request_id != trusted_context.request_id:
                return AgentRunResult(
                    status="failed",
                    plan=plan,
                    guardrails=guardrail_decision,
                    step_results=tuple(results),
                    knowledge_sources=knowledge_sources,
                    usage_events=tuple(usage_events),
                    error_code="TOOL_RESULT_REQUEST_ID_MISMATCH",
                )
            if (
                result.status == ExecutionStatus.AWAITING_APPROVAL
                and result.approval_id is None
            ):
                return AgentRunResult(
                    status="failed",
                    plan=plan,
                    guardrails=guardrail_decision,
                    step_results=tuple(results),
                    knowledge_sources=knowledge_sources,
                    usage_events=tuple(usage_events),
                    error_code="APPROVAL_REFERENCE_MISSING",
                )
            if result.status == ExecutionStatus.SUCCEEDED:
                output_error: str | None = None
                if result.result is None:
                    output_error = "EXECUTOR_OUTPUT_MISSING"
                elif step.tool.output_schema:
                    try:
                        validate(instance=result.result, schema=step.tool.output_schema)
                    except JsonSchemaValidationError:
                        output_error = "EXECUTOR_OUTPUT_SCHEMA_MISMATCH"
                if output_error is not None:
                    result = result.model_copy(
                        update={
                            "status": ExecutionStatus.ACCEPTED,
                            "result": None,
                            "error_code": output_error,
                            "message": (
                                "External execution reported success, but its result "
                                "cannot be trusted. Automatic retry is disabled pending reconciliation."
                            ),
                        }
                    )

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
                    knowledge_sources=knowledge_sources,
                    usage_events=tuple(usage_events),
                    approval_id=result.approval_id,
                )
            if result.status == ExecutionStatus.ACCEPTED:
                return AgentRunResult(
                    status="in_progress",
                    plan=plan,
                    guardrails=guardrail_decision,
                    step_results=tuple(results),
                    knowledge_sources=knowledge_sources,
                    usage_events=tuple(usage_events),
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
                knowledge_sources=knowledge_sources,
                    usage_events=tuple(usage_events),
                error_code=result.error_code,
            )

        final_response_usage_context = ProviderUsageContext(
            organization_id=trusted_context.organization_id,
            user_id=trusted_context.user_id,
            request_id=trusted_context.request_id,
            call_id=uuid4(),
            call_purpose="final_response",
        )
        response = await self._responder.generate(
            user_request=user_request,
            language=language,
            data_classification=data_classification,
            knowledge_context=knowledge_context,
            conversation_context=conversation_context,
            plan_goal=plan.goal,
            response_instructions=plan.final_response_instructions,
            usage_context=final_response_usage_context,
            usage_events=usage_events,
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
            knowledge_sources=knowledge_sources,
                    usage_events=tuple(usage_events),
            response=response,
            usage_events=tuple(usage_events),
        )
