from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import UUID

from dang.core.durable_recovery import (
    DurableHarnessAdmissionError,
    DurableHarnessExecutionSession,
    DurableHarnessRecoveryHandler,
    DurableRecoveryOutcome,
)
from dang.core.durable_resume import DurableHarnessResumeCoordinator
from dang.core.durable_run import DurableRunCoordinator
from dang.core.durable_step_journal import DurableStepJournal
from dang.core.harness import (
    HarnessPolicy,
    TERMINAL_STATES,
    HarnessSnapshot,
    HarnessState,
    transition_run,
)
from dang.core.harness_runtime import (
    HarnessContextManager,
    HarnessEvent,
    HarnessEventSink,
    HarnessEventType,
    HarnessErrorKind,
    NullHarnessEventSink,
    classify_harness_error,
    emit_harness_event,
)
from dang.core.loop_controller import (
    LoopDecision,
    LoopObservation,
    LoopUsageDelta,
    apply_loop_decision,
    evaluate_loop,
    record_trusted_usage,
)
from dang.core.responder import FinalResponseGenerator
from dang.guardrails.engine import GuardrailDecision, GuardrailEngine
from dang.guardrails.prompt_security import (
    PromptSecurityBlocked,
    PromptSecurityClassifier,
    PromptSecurityUnavailable,
)
from dang.knowledge.contracts import KnowledgeSearchResult
from dang.planner.bindings import (
    ArgumentBindingError,
    get_json_pointer,
    set_json_pointer,
)
from dang.planner.planner import ExecutionPlan, Planner
from dang.providers.usage import capture_model_usage
from dang.tools.contracts import (
    ExecutionStatus,
    ToolExecutionRequest,
    ToolExecutionResult,
    TrustedExecutionContext,
)
from dang.tools.dispatcher import ToolDispatcher
from dang.tools.operation_ledger import SupabaseOperationLedger
from dang.tools.operation_worker import OperationOutboxWorker
from dang.tools.registry import ToolRegistry

AgentRunStatus = Literal[
    "completed",
    "awaiting_approval",
    "in_progress",
    "failed",
    "rejected",
    "paused",
    "waiting_for_user",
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
    harness_snapshot: HarnessSnapshot | None = None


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
        operation_ledger: SupabaseOperationLedger | None = None,
        operation_worker: OperationOutboxWorker | None = None,
        knowledge_search: KnowledgeSearchService | None = None,
        max_knowledge_hits: int = 8,
        max_knowledge_context_chars: int = 16000,
        harness_policy: HarnessPolicy | None = None,
        harness_observer: HarnessEventSink | None = None,
        harness_context_manager: HarnessContextManager | None = None,
        durable_recovery_handler: DurableHarnessRecoveryHandler | None = None,
        durable_run_coordinator: DurableRunCoordinator | None = None,
        durable_step_journal: DurableStepJournal | None = None,
        durable_resume_coordinator: DurableHarnessResumeCoordinator | None = None,
        security_classifier: PromptSecurityClassifier | None = None,
        require_security_classifier: bool = False,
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
        self._operation_ledger = operation_ledger
        self._operation_worker = operation_worker
        self._knowledge_search = knowledge_search
        self._max_knowledge_hits = max_knowledge_hits
        self._max_knowledge_context_chars = max_knowledge_context_chars
        self._harness_policy = harness_policy or HarnessPolicy()
        self._harness_observer = harness_observer or NullHarnessEventSink()
        self._harness_context_manager = harness_context_manager or HarnessContextManager(
            max_knowledge_chars=max_knowledge_context_chars,
            max_conversation_chars=16_000,
            max_total_chars=max_knowledge_context_chars + 16_000,
        )
        durable_components = (
            durable_recovery_handler,
            durable_run_coordinator,
            durable_step_journal,
            durable_resume_coordinator,
        )
        if any(component is not None for component in durable_components) and not all(
            component is not None for component in durable_components
        ):
            raise ValueError("Durable Harness dependencies must be injected together")
        self._durable_recovery_handler = durable_recovery_handler
        self._durable_run_coordinator = durable_run_coordinator
        self._durable_step_journal = durable_step_journal
        self._durable_resume_coordinator = durable_resume_coordinator
        self._security_classifier = security_classifier
        self._require_security_classifier = require_security_classifier

    @property
    def durable_harness_configured(self) -> bool:
        return self._durable_recovery_handler is not None

    def _observe_harness(
        self,
        snapshot: HarnessSnapshot,
        trace_id: UUID,
        event_type: HarnessEventType,
        *,
        step_id: str | None = None,
        status: str | None = None,
        error_code: str | None = None,
    ) -> None:
        emit_harness_event(
            self._harness_observer,
            HarnessEvent(
                event_type=event_type,
                run_id=snapshot.run_id,
                organization_id=snapshot.organization_id,
                actor_id=snapshot.actor_id,
                trace_id=trace_id,
                state=snapshot.state.value,
                version=snapshot.version,
                step_id=step_id,
                status=status,
                error_code=error_code,
            ),
        )

    def _record_harness_error(
        self,
        snapshot: HarnessSnapshot,
        trace_id: UUID,
        error: Exception,
        *,
        side_effect_started: bool = False,
    ) -> tuple[HarnessSnapshot, str]:
        classification = classify_harness_error(
            error,
            side_effect_started=side_effect_started,
        )
        target = (
            HarnessState.UNKNOWN_OUTCOME
            if classification.kind == HarnessErrorKind.UNKNOWN_OUTCOME
            else HarnessState.FAILED
        )
        failed = transition_run(
            snapshot,
            target,
            expected_version=snapshot.version,
            error_code=classification.code,
        )
        self._observe_harness(
            failed,
            trace_id,
            HarnessEventType.RUN_FAILED,
            status=target.value,
            error_code=classification.code,
        )
        return failed, classification.code

    async def accept_operation(
        self,
        *,
        request: ToolExecutionRequest,
        context: TrustedExecutionContext,
    ) -> ToolExecutionResult:
        """Authorize and durably enqueue a caller-requested tool operation."""
        if self._operation_ledger is None:
            raise RuntimeError("Durable operation acceptance is not configured")
        tools = await self._tool_registry.list_available(context.organization_id)
        effective_permissions = set(context.permissions)
        effective_permissions.update(
            f"tool:{tool.tool_id}:execute"
            for tool in tools
            if context.role in tool.allowed_roles
        )
        trusted_context = context.model_copy(update={"permissions": effective_permissions})
        return await self._dispatcher.accept_operation(
            request,
            trusted_context,
            ledger=self._operation_ledger,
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
        durable_session: DurableHarnessExecutionSession | None = None
        durable_restoration = None
        available_tools = None
        if self.durable_harness_configured:
            available_tools = await self._tool_registry.list_available(context.organization_id)
            admission = await self._durable_recovery_handler.prepare(
                organization_id=context.organization_id,
                actor_id=context.user_id,
                request_id=context.request_id,
                user_request=user_request,
                language=language,
                data_classification=data_classification,
                knowledge_context=knowledge_context,
                conversation_context=conversation_context,
                actor_role=context.role,
                current_tools=available_tools,
            )
            if admission.outcome in {
                DurableRecoveryOutcome.PLAN_REQUIRED,
                DurableRecoveryOutcome.RESUMABLE,
            } and admission.record is not None and admission.lease is not None:
                durable_restoration = admission.restoration
                initial_snapshot = (
                    durable_restoration.snapshot
                    if durable_restoration is not None
                    else HarnessSnapshot(
                        run_id=admission.record.run_id,
                        organization_id=context.organization_id,
                        actor_id=context.user_id,
                        request_id=context.request_id,
                        policy=self._harness_policy,
                    )
                )
                durable_session = DurableHarnessExecutionSession(
                    run_coordinator=self._durable_run_coordinator,
                    step_journal=self._durable_step_journal,
                    resume_coordinator=self._durable_resume_coordinator,
                    record=admission.record,
                    lease=admission.lease,
                    snapshot=initial_snapshot,
                )
                run_snapshot = initial_snapshot
            elif (
                admission.outcome == DurableRecoveryOutcome.TERMINAL
                and admission.record is not None
                and admission.restoration is not None
            ):
                durable_restoration = admission.restoration
                run_snapshot = durable_restoration.snapshot
            else:
                raise DurableHarnessAdmissionError(admission.outcome, admission.reason)
        else:
            run_snapshot = HarnessSnapshot(
                run_id=context.request_id,
                organization_id=context.organization_id,
                actor_id=context.user_id,
                request_id=context.request_id,
                policy=self._harness_policy,
            )
        self._observe_harness(
            run_snapshot, context.trace_id, HarnessEventType.RUN_STARTED, status="started"
        )
        if run_snapshot.state == HarnessState.CREATED:
            run_snapshot = transition_run(
                run_snapshot,
                HarnessState.PLANNING,
                expected_version=run_snapshot.version,
            )
        try:
            tools = (
                available_tools
                if available_tools is not None
                else await self._tool_registry.list_available(context.organization_id)
            )
        except Exception as exc:
            self._record_harness_error(run_snapshot, context.trace_id, exc)
            if durable_session is not None:
                await durable_session.release()
            raise
        effective_permissions = set(context.permissions)
        effective_permissions.update(
            f"tool:{tool.tool_id}:execute"
            for tool in tools
            if context.role in tool.allowed_roles
        )
        trusted_context = context.model_copy(
            update={"permissions": effective_permissions}
        )

        if run_snapshot.state not in TERMINAL_STATES and run_snapshot.state != HarnessState.RUNNING:
            run_snapshot = transition_run(
                run_snapshot,
                HarnessState.RUNNING,
                expected_version=run_snapshot.version,
            )

        if run_snapshot.state not in TERMINAL_STATES and self._security_classifier is None and self._require_security_classifier:
            security_error = PromptSecurityUnavailable("SECURITY_CLASSIFIER_NOT_CONFIGURED")
            failed, error_code = self._record_harness_error(
                run_snapshot, context.trace_id, security_error
            )
            if durable_session is not None:
                await durable_session.finish(status="failed", error_code=error_code)
            raise security_error

        if run_snapshot.state not in TERMINAL_STATES and self._security_classifier is not None:
            try:
                with capture_model_usage() as security_usage:
                    await self._security_classifier.assert_safe(
                        text=user_request,
                        language=language,
                        data_classification=data_classification,
                    )
            except PromptSecurityBlocked as exc:
                meter = security_usage.summary()
                run_snapshot = record_trusted_usage(
                    run_snapshot,
                    LoopUsageDelta(
                        model_calls=meter.model_calls,
                        total_tokens=meter.total_tokens,
                        estimated_cost_microusd=meter.estimated_cost_microusd,
                        unmetered_model_calls=meter.unmetered_calls,
                        unpriced_model_calls=meter.unpriced_calls,
                    ),
                    expected_version=run_snapshot.version,
                )
                run_snapshot = transition_run(
                    run_snapshot,
                    HarnessState.REJECTED,
                    expected_version=run_snapshot.version,
                    error_code="PROMPT_SECURITY_BLOCKED",
                )
                self._observe_harness(
                    run_snapshot,
                    context.trace_id,
                    HarnessEventType.RUN_FAILED,
                    status="rejected",
                    error_code="PROMPT_SECURITY_BLOCKED",
                )
                if durable_session is not None:
                    await durable_session.finish(
                        status="blocked",
                        error_code="PROMPT_SECURITY_BLOCKED",
                    )
                raise exc
            except Exception as exc:
                meter = security_usage.summary()
                run_snapshot = record_trusted_usage(
                    run_snapshot,
                    LoopUsageDelta(
                        model_calls=meter.model_calls,
                        total_tokens=meter.total_tokens,
                        estimated_cost_microusd=meter.estimated_cost_microusd,
                        unmetered_model_calls=meter.unmetered_calls,
                        unpriced_model_calls=meter.unpriced_calls,
                    ),
                    expected_version=run_snapshot.version,
                )
                _, error_code = self._record_harness_error(
                    run_snapshot, context.trace_id, exc
                )
                if durable_session is not None:
                    await durable_session.finish(
                        status="failed",
                        error_code=error_code,
                    )
                raise PromptSecurityUnavailable(
                    "SECURITY_CLASSIFIER_UNAVAILABLE"
                ) from exc
            else:
                meter = security_usage.summary()
                run_snapshot = record_trusted_usage(
                    run_snapshot,
                    LoopUsageDelta(
                        model_calls=meter.model_calls,
                        total_tokens=meter.total_tokens,
                        estimated_cost_microusd=meter.estimated_cost_microusd,
                        unmetered_model_calls=meter.unmetered_calls,
                        unpriced_model_calls=meter.unpriced_calls,
                    ),
                    expected_version=run_snapshot.version,
                )

        knowledge_sources: tuple[KnowledgeSourceReference, ...] = ()
        if self._knowledge_search is not None:
            try:
                search_result = await self._knowledge_search.search(
                    organization_id=trusted_context.organization_id,
                    query=user_request,
                    limit=self._max_knowledge_hits,
                    access_token=access_token,
                )
            except Exception as exc:
                self._record_harness_error(run_snapshot, context.trace_id, exc)
                if durable_session is not None:
                    await durable_session.release()
                raise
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

        bounded_context = self._harness_context_manager.bound(
            knowledge=knowledge_context,
            conversation=conversation_context,
        )
        knowledge_context = bounded_context.knowledge
        conversation_context = bounded_context.conversation

        try:
            with capture_model_usage() as planning_usage:
                if durable_restoration is not None:
                    plan = durable_restoration.plan
                else:
                    plan = await self._planner.plan(
                        user_request=user_request,
                        tools=tools,
                        role=trusted_context.role,
                        language=language,
                        data_classification=data_classification,
                        knowledge_context=knowledge_context,
                        conversation_context=conversation_context,
                    )
            guardrail_decision = await self._guardrails.evaluate_plan(
                plan=plan,
                context=trusted_context,
            )
        except Exception as exc:
            self._record_harness_error(run_snapshot, context.trace_id, exc)
            if durable_session is not None:
                await durable_session.release()
            raise
        if run_snapshot.state != HarnessState.RUNNING:
            run_snapshot = transition_run(
                run_snapshot, HarnessState.RUNNING, expected_version=run_snapshot.version
            )
        self._observe_harness(
            run_snapshot, context.trace_id, HarnessEventType.PLAN_READY, status="planned"
        )
        planning_meter = planning_usage.summary()
        run_snapshot = record_trusted_usage(
            run_snapshot,
            LoopUsageDelta(
                model_calls=(
                    planning_meter.model_calls
                    if durable_restoration is not None
                    else max(1, planning_meter.model_calls)
                ),
                total_tokens=planning_meter.total_tokens,
                estimated_cost_microusd=planning_meter.estimated_cost_microusd,
                unmetered_model_calls=(
                    planning_meter.unmetered_calls
                    + int(durable_restoration is None and planning_meter.model_calls == 0)
                ),
                unpriced_model_calls=(
                    planning_meter.unpriced_calls
                    + int(durable_restoration is None and planning_meter.model_calls == 0)
                ),
            ),
            expected_version=run_snapshot.version,
        )

        successful_results: dict[str, ToolExecutionResult] = (
            dict(durable_restoration.completed_results)
            if durable_restoration is not None
            else {}
        )
        successful_steps: set[str] = set(successful_results)
        results: list[tuple[str, ToolExecutionResult]] = list(successful_results.items())
        action_fingerprints: list[str] = []
        tool_steps = [step for step in plan.steps if step.kind != "respond"]
        use_durable_acceptance = (
            self._operation_ledger is not None
            and len(tool_steps) == 1
            and not tool_steps[0].depends_on
        )
        if durable_session is not None:
            next_step_id = next(
                (
                    step.step_id
                    for step in tool_steps
                    if step.step_id not in successful_steps
                ),
                None,
            )
            try:
                await durable_session.save_checkpoint(
                    snapshot=run_snapshot,
                    plan=plan,
                    completed_results=tuple(successful_results.items()),
                    current_step_id=next_step_id,
                )
                run_snapshot = durable_session.snapshot
            except Exception:
                await durable_session.release()
                raise
        for step in plan.steps:
            if step.kind == "respond" or step.step_id in successful_steps:
                continue
            if any(dependency not in successful_steps for dependency in step.depends_on):
                run_snapshot = transition_run(
                    run_snapshot,
                    HarnessState.FAILED,
                    expected_version=run_snapshot.version,
                    error_code="DEPENDENCY_NOT_MET",
                )
                if durable_session is not None:
                    await durable_session.finish(status="failed", error_code="DEPENDENCY_NOT_MET")
                return AgentRunResult(
                    status="failed",
                    plan=plan,
                    guardrails=guardrail_decision,
                    step_results=tuple(results),
                    knowledge_sources=knowledge_sources,
                    harness_snapshot=run_snapshot,
                    error_code="DEPENDENCY_NOT_MET",
                )
            if step.tool is None:
                run_snapshot = transition_run(
                    run_snapshot,
                    HarnessState.REJECTED,
                    expected_version=run_snapshot.version,
                    error_code="TOOL_DEFINITION_MISSING",
                )
                if durable_session is not None:
                    await durable_session.finish(status="blocked", error_code="TOOL_DEFINITION_MISSING")
                return AgentRunResult(
                    status="rejected",
                    plan=plan,
                    guardrails=guardrail_decision,
                    step_results=tuple(results),
                    knowledge_sources=knowledge_sources,
                    harness_snapshot=run_snapshot,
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
                run_snapshot = transition_run(
                    run_snapshot,
                    HarnessState.FAILED,
                    expected_version=run_snapshot.version,
                    error_code="ARGUMENT_BINDING_FAILED",
                )
                if durable_session is not None:
                    await durable_session.finish(status="failed", error_code="ARGUMENT_BINDING_FAILED")
                return AgentRunResult(
                    status="failed",
                    plan=plan,
                    guardrails=guardrail_decision,
                    step_results=tuple(results),
                    knowledge_sources=knowledge_sources,

                    harness_snapshot=run_snapshot,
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
            fingerprint_input = json.dumps(
                {"tool_id": step.tool.tool_id, "arguments": resolved_arguments},
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            )
            action_fingerprint = hashlib.sha256(
                fingerprint_input.encode("utf-8")
            ).hexdigest()
            action_fingerprints.append(action_fingerprint)
            loop_evaluation = evaluate_loop(
                run_snapshot,
                LoopObservation(recent_action_fingerprints=tuple(action_fingerprints[-12:])),
            )
            if loop_evaluation.decision != LoopDecision.CONTINUE:
                run_snapshot = apply_loop_decision(
                    run_snapshot, loop_evaluation, expected_version=run_snapshot.version
                )
                self._observe_harness(
                    run_snapshot,
                    context.trace_id,
                    HarnessEventType.RUN_PAUSED,
                    status=run_snapshot.state.value,
                    error_code=loop_evaluation.reason_code,
                )
                if durable_session is not None:
                    try:
                        await durable_session.save_checkpoint(
                            snapshot=run_snapshot,
                            plan=plan,
                            completed_results=tuple(successful_results.items()),
                            current_step_id=step.step_id,
                        )
                        run_snapshot = durable_session.snapshot
                    except Exception:
                        await durable_session.release()
                        raise
                    await durable_session.release()
                return AgentRunResult(
                    status=(
                        "paused"
                        if run_snapshot.state == HarnessState.PAUSED
                        else "waiting_for_user"
                    ),
                    plan=plan,
                    guardrails=guardrail_decision,
                    step_results=tuple(results),
                    knowledge_sources=knowledge_sources,
                    harness_snapshot=run_snapshot,
                    error_code=loop_evaluation.reason_code,
                )

            execution_request = ToolExecutionRequest(
                tool_id=step.tool.tool_id,
                tool_version=step.tool.version,
                arguments=resolved_arguments,
                idempotency_key=idempotency_key,
            )
            durable_intent = None
            if durable_session is not None:
                try:
                    durable_intent = await durable_session.begin_tool_step(
                        step_id=step.step_id,
                        tool_id=step.tool.tool_id,
                        tool_version=step.tool.version,
                        arguments=resolved_arguments,
                        idempotency_key=idempotency_key,
                        execution_target_ref=step.tool.execution_target_ref,
                    )
                except Exception:
                    await durable_session.release()
                    raise
            self._observe_harness(
                run_snapshot,
                context.trace_id,
                HarnessEventType.TOOL_STARTED,
                step_id=step.step_id,
                status="dispatching",
            )
            try:
                if use_durable_acceptance:
                    result = await self._dispatcher.accept_operation(
                        execution_request,
                        trusted_context,
                        ledger=self._operation_ledger,
                    )
                else:
                    result = await self._dispatcher.dispatch(
                        execution_request, trusted_context
                    )
            except Exception as exc:
                self._record_harness_error(
                    run_snapshot,
                    context.trace_id,
                    exc,
                    side_effect_started=not use_durable_acceptance,
                )
                if durable_session is not None:
                    await durable_session.release()
                raise
            if durable_session is not None and durable_intent is not None:
                try:
                    if result.status == ExecutionStatus.SUCCEEDED:
                        await durable_session.finish_tool_step(
                            durable_intent,
                            status="succeeded",
                            result=result.result,
                            external_execution_id=result.external_execution_id,
                        )
                    elif result.status == ExecutionStatus.AWAITING_APPROVAL:
                        await durable_session.finish_tool_step(
                            durable_intent,
                            status="awaiting_approval",
                            result=result.result,
                            error_code=result.error_code,
                        )
                    elif result.status == ExecutionStatus.ACCEPTED:
                        if result.external_execution_id:
                            await durable_session.attach_external_execution(
                                durable_intent,
                                external_execution_id=result.external_execution_id,
                            )
                    else:
                        await durable_session.finish_tool_step(
                            durable_intent,
                            status="failed",
                            result=result.result,
                            error_code=result.error_code or "TOOL_EXECUTION_FAILED",
                            external_execution_id=result.external_execution_id,
                        )
                except Exception:
                    await durable_session.release()
                    raise
            results.append((step.step_id, result))
            self._observe_harness(
                run_snapshot,
                context.trace_id,
                HarnessEventType.TOOL_FINISHED,
                step_id=step.step_id,
                status=result.status.value,
                error_code=result.error_code,
            )
            run_snapshot = record_trusted_usage(
                run_snapshot,
                LoopUsageDelta(
                    completed_steps=int(result.status == ExecutionStatus.SUCCEEDED),
                    tool_calls=1,
                ),
                expected_version=run_snapshot.version,
            )

            if result.status == ExecutionStatus.SUCCEEDED:
                successful_steps.add(step.step_id)
                successful_results[step.step_id] = result
                if durable_session is not None:
                    next_step_id = next(
                        (
                            candidate.step_id
                            for candidate in tool_steps
                            if candidate.step_id not in successful_steps
                        ),
                        None,
                    )
                    try:
                        await durable_session.save_checkpoint(
                            snapshot=run_snapshot,
                            plan=plan,
                            completed_results=tuple(successful_results.items()),
                            current_step_id=next_step_id,
                        )
                        run_snapshot = durable_session.snapshot
                    except Exception:
                        await durable_session.release()
                        raise
                continue
            if result.status == ExecutionStatus.AWAITING_APPROVAL:
                run_snapshot = transition_run(
                    run_snapshot,
                    HarnessState.WAITING_FOR_APPROVAL,
                    expected_version=run_snapshot.version,
                )
                self._observe_harness(
                    run_snapshot,
                    context.trace_id,
                    HarnessEventType.RUN_PAUSED,
                    step_id=step.step_id,
                    status="awaiting_approval",
                    error_code=result.error_code,
                )
                if durable_session is not None:
                    try:
                        await durable_session.save_checkpoint(
                            snapshot=run_snapshot,
                            plan=plan,
                            completed_results=tuple(successful_results.items()),
                            current_step_id=step.step_id,
                        )
                        run_snapshot = durable_session.snapshot
                    except Exception:
                        await durable_session.release()
                        raise
                    await durable_session.release()
                return AgentRunResult(
                    status="awaiting_approval",
                    plan=plan,
                    guardrails=guardrail_decision,
                    step_results=tuple(results),
                    knowledge_sources=knowledge_sources,

                    harness_snapshot=run_snapshot,
                )
            if result.status == ExecutionStatus.ACCEPTED:
                if durable_session is not None:
                    try:
                        await durable_session.save_checkpoint(
                            snapshot=run_snapshot,
                            plan=plan,
                            completed_results=tuple(successful_results.items()),
                            current_step_id=step.step_id,
                        )
                        run_snapshot = durable_session.snapshot
                    except Exception:
                        await durable_session.release()
                        raise
                    await durable_session.release()
                return AgentRunResult(
                    status="in_progress",
                    plan=plan,
                    guardrails=guardrail_decision,
                    step_results=tuple(results),
                    knowledge_sources=knowledge_sources,

                    harness_snapshot=run_snapshot,
                )
            terminal_state = (
                HarnessState.REJECTED
                if result.status == ExecutionStatus.REJECTED
                else HarnessState.FAILED
            )
            terminal_error = result.error_code or "TOOL_EXECUTION_FAILED"
            self._observe_harness(
                run_snapshot,
                context.trace_id,
                HarnessEventType.RUN_FAILED,
                step_id=step.step_id,
                status=terminal_state.value,
                error_code=terminal_error,
            )
            run_snapshot = transition_run(
                run_snapshot, terminal_state,
                expected_version=run_snapshot.version,
                error_code=terminal_error,
            )
            if durable_session is not None:
                await durable_session.finish(
                    status=(
                        "blocked"
                        if result.status == ExecutionStatus.REJECTED
                        else "failed"
                    ),
                    error_code=terminal_error,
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
                harness_snapshot=run_snapshot,
                error_code=result.error_code,
            )

        final_loop_evaluation = evaluate_loop(run_snapshot)
        if final_loop_evaluation.decision != LoopDecision.CONTINUE:
            run_snapshot = apply_loop_decision(
                run_snapshot, final_loop_evaluation,
                expected_version=run_snapshot.version,
            )
            self._observe_harness(
                run_snapshot,
                context.trace_id,
                HarnessEventType.RUN_PAUSED,
                status=run_snapshot.state.value,
                error_code=final_loop_evaluation.reason_code,
            )
            if durable_session is not None:
                try:
                    await durable_session.save_checkpoint(
                        snapshot=run_snapshot,
                        plan=plan,
                        completed_results=tuple(successful_results.items()),
                        current_step_id=None,
                    )
                    run_snapshot = durable_session.snapshot
                except Exception:
                    await durable_session.release()
                    raise
                await durable_session.release()
            return AgentRunResult(
                status=(
                    "paused"
                    if run_snapshot.state == HarnessState.PAUSED
                    else "waiting_for_user"
                ),
                plan=plan,
                guardrails=guardrail_decision,
                step_results=tuple(results),
                knowledge_sources=knowledge_sources,
                harness_snapshot=run_snapshot,
                error_code=final_loop_evaluation.reason_code,
            )
        try:
            if durable_session is not None:
                await durable_session.renew()
            with capture_model_usage() as response_usage:
                response = await self._responder.generate(
                    user_request=user_request,
                    language=language,
                    data_classification=data_classification,
                    knowledge_context=knowledge_context,
                    conversation_context=conversation_context,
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
        except Exception as exc:
            self._record_harness_error(run_snapshot, context.trace_id, exc)
            if durable_session is not None:
                await durable_session.release()
            raise
        response_meter = response_usage.summary()
        run_snapshot = record_trusted_usage(
            run_snapshot,
            LoopUsageDelta(
                model_calls=max(1, response_meter.model_calls),
                total_tokens=response_meter.total_tokens,
                estimated_cost_microusd=response_meter.estimated_cost_microusd,
                unmetered_model_calls=(
                    response_meter.unmetered_calls
                    + int(response_meter.model_calls == 0)
                ),
                unpriced_model_calls=(
                    response_meter.unpriced_calls
                    + int(response_meter.model_calls == 0)
                ),
            ),
            expected_version=run_snapshot.version,
        )
        if durable_session is not None:
            try:
                await durable_session.save_checkpoint(
                    snapshot=run_snapshot,
                    plan=plan,
                    completed_results=tuple(successful_results.items()),
                    current_step_id=None,
                )
                run_snapshot = durable_session.snapshot
                await durable_session.finish(status="succeeded")
            except Exception:
                await durable_session.release()
                raise
        run_snapshot = transition_run(
            run_snapshot, HarnessState.COMPLETED, expected_version=run_snapshot.version
        )
        self._observe_harness(
            run_snapshot, context.trace_id, HarnessEventType.RUN_FINISHED, status="completed"
        )
        return AgentRunResult(
            status="completed",
            plan=plan,
            guardrails=guardrail_decision,
            step_results=tuple(results),
            knowledge_sources=knowledge_sources,

            harness_snapshot=run_snapshot,
            response=response,
        )
