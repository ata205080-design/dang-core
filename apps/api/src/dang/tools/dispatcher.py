from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from jsonschema import ValidationError as JsonSchemaValidationError
from jsonschema import validate
from pydantic import ValidationError

from dang.audit.events import AuditEvent

from dang.tools.approvals import ApprovalStore, validate_approval
from dang.core.harness_runtime import SandboxViolation, ToolExecutionSandbox
from dang.tools.contracts import (
    ExecutionStatus,
    ExecutorResult,
    RiskLevel,
    ToolExecutionRequest,
    ToolExecutionResult,
    TrustedExecutionContext,
)
from dang.tools.idempotency import IdempotencyStore
from dang.tools.operation_ledger import (
    OperationOutcome,
    SupabaseOperationLedger,
    canonical_operation_fingerprint,
)
from dang.tools.policy import PolicyDenied, authorize_tool
from dang.tools.registry import ToolRegistry
from dang.tools.supabase_execution_persistence import (
    ReservationOutcome,
    SupabaseExecutionPersistence,
)


class ToolExecutor(Protocol):
    async def execute(self, payload: dict[str, Any]) -> ExecutorResult: ...


_SENSITIVE_RESULT_KEY_PARTS = (
    "password",
    "secret",
    "token",
    "authorization",
    "cookie",
    "credential",
    "api_key",
    "apikey",
)


def _contains_sensitive_result_key(value: Any) -> bool:
    if isinstance(value, dict):
        for key, child in value.items():
            normalized = str(key).lower().replace("-", "_")
            if any(part in normalized for part in _SENSITIVE_RESULT_KEY_PARTS):
                return True
            if _contains_sensitive_result_key(child):
                return True
    elif isinstance(value, list):
        return any(_contains_sensitive_result_key(item) for item in value)
    return False


def _is_valid_output(result: dict, output_schema: dict) -> bool:
    try:
        validate(instance=result, schema=output_schema)
        return True
    except (JsonSchemaValidationError, TypeError, ValueError):
        return False


def _restore_validated_replay(
    response: dict,
    *,
    request_id,
    output_schema: dict,
) -> ToolExecutionResult:
    try:
        replay = ToolExecutionResult.model_validate(response)
        if replay.status == ExecutionStatus.SUCCEEDED:
            if replay.result is None:
                raise ValueError("Successful replay is missing its result payload")
            if output_schema:
                validate(instance=replay.result, schema=output_schema)
        return replay
    except (ValidationError, JsonSchemaValidationError, ValueError, TypeError):
        return ToolExecutionResult(
            request_id=request_id,
            status=ExecutionStatus.FAILED,
            error_code="IDEMPOTENCY_REPLAY_INVALID",
        )


class ToolDispatcher:
    def __init__(
        self,
        *,
        registry: ToolRegistry,
        idempotency: IdempotencyStore,
        approvals: ApprovalStore,
        executor: ToolExecutor,
        execution_persistence: SupabaseExecutionPersistence | None = None,
        sandbox: ToolExecutionSandbox | None = None,
        audit_writer=None,
    ) -> None:
        self._registry = registry
        self._idempotency = idempotency
        self._approvals = approvals
        self._executor = executor
        self._execution_persistence = execution_persistence
        self._sandbox = sandbox or ToolExecutionSandbox()
        self._audit_writer = audit_writer

    async def accept_operation(
        self,
        request: ToolExecutionRequest,
        context: TrustedExecutionContext,
        *,
        ledger: SupabaseOperationLedger,
    ) -> ToolExecutionResult:
        """Validate and durably accept one tool operation without executing it."""
        tool = await self._registry.get(context.organization_id, request.tool_id)
        if tool is None:
            return ToolExecutionResult(
                request_id=context.request_id,
                status=ExecutionStatus.REJECTED,
                error_code="TOOL_NOT_FOUND",
            )

        try:
            authorize_tool(tool, context)
        except PolicyDenied as exc:
            return ToolExecutionResult(
                request_id=context.request_id,
                status=ExecutionStatus.REJECTED,
                error_code="POLICY_DENIED",
                message=str(exc),
            )

        if tool.version != request.tool_version:
            return ToolExecutionResult(
                request_id=context.request_id,
                status=ExecutionStatus.REJECTED,
                error_code="TOOL_VERSION_MISMATCH",
            )

        try:
            validate(instance=request.arguments, schema=tool.input_schema)
        except JsonSchemaValidationError:
            return ToolExecutionResult(
                request_id=context.request_id,
                status=ExecutionStatus.REJECTED,
                error_code="INVALID_TOOL_ARGUMENTS",
            )

        payload = {
            "contract_version": "1.2",
            "request_id": str(context.request_id),
            "trace_id": str(context.trace_id),
            "organization_id": str(context.organization_id),
            "actor": {"user_id": str(context.user_id), "role": context.role},
            "tool": {
                "tool_id": tool.tool_id,
                "version": tool.version,
                "execution_provider": tool.execution_provider,
                "execution_target_ref": tool.execution_target_ref,
            },
            "input": request.arguments,
            "execution": {
                "idempotency_key": request.idempotency_key,
                "approval_id": str(request.approval_id) if request.approval_id else None,
            },
        }
        try:
            self._sandbox.validate_request(payload)
        except SandboxViolation:
            return ToolExecutionResult(
                request_id=context.request_id,
                status=ExecutionStatus.REJECTED,
                error_code="SANDBOX_REQUEST_REJECTED",
            )

        # Request and trace IDs are observability metadata, not operation
        # semantics. Excluding them keeps retries stable when a client reuses
        # the same idempotency key with a fresh request/trace ID.
        fingerprint_payload = {
            key: value
            for key, value in payload.items()
            if key not in {"request_id", "trace_id"}
        }
        fingerprint = canonical_operation_fingerprint(
            organization_id=context.organization_id,
            actor_user_id=context.user_id,
            operation_type="tool.execute.v1",
            payload=fingerprint_payload,
        )

        if tool.approval_required or tool.risk_level in {RiskLevel.HIGH, RiskLevel.CRITICAL}:
            if self._execution_persistence is None:
                return ToolExecutionResult(
                    request_id=context.request_id,
                    status=ExecutionStatus.REJECTED,
                    error_code="APPROVAL_PERSISTENCE_REQUIRED",
                )
            approval = None
            if request.approval_id is not None:
                approval = await self._execution_persistence.get_approval(
                    organization_id=context.organization_id,
                    approval_id=request.approval_id,
                )
            if not validate_approval(
                approval,
                organization_id=context.organization_id,
                request_id=context.request_id,
                requester_id=context.user_id,
                payload_fingerprint=hashlib.sha256(
                    json.dumps(
                        {
                            "tool_id": tool.tool_id,
                            "version": tool.version,
                            "execution_provider": tool.execution_provider,
                            "execution_target_ref": tool.execution_target_ref,
                            "organization_id": str(context.organization_id),
                            "actor_user_id": str(context.user_id),
                            "arguments": request.arguments,
                        },
                        sort_keys=True,
                        separators=(",", ":"),
                    ).encode()
                ).hexdigest(),
                tool_id=tool.tool_id,
                tool_version=tool.version,
            ):
                approval_id = None
                if request.approval_id is None:
                    approval_id = await self._execution_persistence.create_approval_request(
                        organization_id=context.organization_id,
                        request_id=context.request_id,
                        requester_id=context.user_id,
                        tool_id=tool.tool_id,
                        tool_version=tool.version,
                        payload_fingerprint=hashlib.sha256(
                            json.dumps(
                                {
                                    "tool_id": tool.tool_id,
                                    "version": tool.version,
                                    "execution_provider": tool.execution_provider,
                                    "execution_target_ref": tool.execution_target_ref,
                                    "organization_id": str(context.organization_id),
                                    "actor_user_id": str(context.user_id),
                                    "arguments": request.arguments,
                                },
                                sort_keys=True,
                                separators=(",", ":"),
                            ).encode()
                        ).hexdigest(),
                        expires_at=datetime.now(UTC) + timedelta(minutes=15),
                        execution_snapshot={
                            "tool_id": tool.tool_id,
                            "tool_version": tool.version,
                            "arguments": request.arguments,
                            "idempotency_key": request.idempotency_key,
                        },
                    )
                return ToolExecutionResult(
                    request_id=context.request_id,
                    status=ExecutionStatus.AWAITING_APPROVAL,
                    error_code="APPROVAL_REQUIRED",
                    approval_id=approval_id,
                )

            approval_fingerprint = hashlib.sha256(
                json.dumps(
                    {
                        "tool_id": tool.tool_id,
                        "version": tool.version,
                        "execution_provider": tool.execution_provider,
                        "execution_target_ref": tool.execution_target_ref,
                        "organization_id": str(context.organization_id),
                        "actor_user_id": str(context.user_id),
                        "arguments": request.arguments,
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode()
            ).hexdigest()
            snapshot = await self._execution_persistence.get_approval_execution_snapshot(
                organization_id=context.organization_id,
                approval_id=approval.approval_id,
                requester_id=context.user_id,
                tool_id=tool.tool_id,
                tool_version=tool.version,
                payload_fingerprint=approval_fingerprint,
            )
            expected_snapshot = {
                "tool_id": tool.tool_id,
                "tool_version": tool.version,
                "arguments": request.arguments,
                "idempotency_key": request.idempotency_key,
            }
            if snapshot != expected_snapshot:
                return ToolExecutionResult(
                    request_id=context.request_id,
                    status=ExecutionStatus.REJECTED,
                    error_code="APPROVAL_SNAPSHOT_MISMATCH",
                )

        accepted = await ledger.accept(
            organization_id=context.organization_id,
            actor_user_id=context.user_id,
            operation_type="tool.execute.v1",
            idempotency_key=request.idempotency_key,
            request_fingerprint_version=1,
            request_fingerprint=fingerprint,
            request_id=str(context.request_id),
            payload=payload,
        )
        if accepted.outcome == OperationOutcome.CONFLICT:
            return ToolExecutionResult(
                request_id=context.request_id,
                status=ExecutionStatus.REJECTED,
                error_code="OPERATION_IDEMPOTENCY_CONFLICT",
            )
        if accepted.operation_id is None:
            return ToolExecutionResult(
                request_id=context.request_id,
                status=ExecutionStatus.FAILED,
                error_code="OPERATION_ACCEPTANCE_INVALID",
            )
        if accepted.status == "succeeded":
            result = accepted.result
            if _contains_sensitive_result_key(result):
                return ToolExecutionResult(
                    request_id=context.request_id,
                    status=ExecutionStatus.FAILED,
                    error_code="OPERATION_REPLAY_SENSITIVE_RESULT",
                    operation_id=accepted.operation_id,
                )
            if result is None or (tool.output_schema and not _is_valid_output(result, tool.output_schema)):
                return ToolExecutionResult(
                    request_id=context.request_id,
                    status=ExecutionStatus.FAILED,
                    error_code="OPERATION_REPLAY_INVALID",
                    operation_id=accepted.operation_id,
                )
            return ToolExecutionResult(
                request_id=context.request_id,
                status=ExecutionStatus.SUCCEEDED,
                result=result,
                operation_id=accepted.operation_id,
            )
        if accepted.status in {"final_failure", "cancelled", "unknown_outcome"}:
            return ToolExecutionResult(
                request_id=context.request_id,
                status=ExecutionStatus.FAILED,
                error_code=accepted.error_code or "OPERATION_TERMINAL_FAILURE",
                operation_id=accepted.operation_id,
            )
        return ToolExecutionResult(
            request_id=context.request_id,
            status=ExecutionStatus.ACCEPTED,
            message="Operation accepted for background execution",
            operation_id=accepted.operation_id,
        )

    async def dispatch(
        self,
        request: ToolExecutionRequest,
        context: TrustedExecutionContext,
        *,
        audit: bool = True,
    ) -> ToolExecutionResult:
        """Dispatch a tool and optionally append bounded accountability metadata."""
        if self._audit_writer is None or not audit:
            return await self._dispatch(request, context)

        try:
            result = await self._dispatch(request, context)
        except Exception:
            await self._record_dispatch_audit(
                request=request,
                context=context,
                event_type="tool.dispatch.failed",
                outcome="failure",
                status="exception",
                error_code="DISPATCH_EXCEPTION",
            )
            raise

        if result.status == ExecutionStatus.AWAITING_APPROVAL:
            # Approval creation is already audited transactionally by its SQL RPC.
            return result
        if result.status == ExecutionStatus.ACCEPTED:
            # Acceptance is not evidence that an external side effect completed.
            return result
        if result.status == ExecutionStatus.REJECTED:
            event_type, outcome = "tool.dispatch.denied", "denied"
        elif result.status == ExecutionStatus.SUCCEEDED:
            event_type, outcome = "tool.dispatch.completed", "success"
        else:
            event_type, outcome = "tool.dispatch.failed", "failure"

        await self._record_dispatch_audit(
            request=request,
            context=context,
            event_type=event_type,
            outcome=outcome,
            status=result.status.value,
            error_code=result.error_code,
        )
        return result

    async def _record_dispatch_audit(
        self,
        *,
        request: ToolExecutionRequest,
        context: TrustedExecutionContext,
        event_type: str,
        outcome: str,
        status: str,
        error_code: str | None,
    ) -> None:
        details: dict[str, object] = {
            "request_id": str(context.request_id),
            "tool_name": request.tool_id,
            "status": status,
        }
        if error_code:
            details["error_code"] = error_code[:160]
        await self._audit_writer.record(
            AuditEvent(
                organization_id=context.organization_id,
                actor_user_id=context.user_id,
                event_type=event_type,
                outcome=outcome,
                target_type="tool",
                target_id=request.tool_id,
                trace_id=str(context.trace_id),
                details=details,
            )
        )

    async def _dispatch(
        self,
        request: ToolExecutionRequest,
        context: TrustedExecutionContext,
    ) -> ToolExecutionResult:
        tool = await self._registry.get(context.organization_id, request.tool_id)
        if tool is None:
            return ToolExecutionResult(
                request_id=context.request_id,
                status=ExecutionStatus.REJECTED,
                error_code="TOOL_NOT_FOUND",
            )

        try:
            authorize_tool(tool, context)
        except PolicyDenied as exc:
            return ToolExecutionResult(
                request_id=context.request_id,
                status=ExecutionStatus.REJECTED,
                error_code="POLICY_DENIED",
                message=str(exc),
            )

        if tool.version != request.tool_version:
            return ToolExecutionResult(
                request_id=context.request_id,
                status=ExecutionStatus.REJECTED,
                error_code="TOOL_VERSION_MISMATCH",
            )

        try:
            validate(instance=request.arguments, schema=tool.input_schema)
        except JsonSchemaValidationError:
            return ToolExecutionResult(
                request_id=context.request_id,
                status=ExecutionStatus.REJECTED,
                error_code="INVALID_TOOL_ARGUMENTS",
            )

        canonical = json.dumps(
            {
                "tool_id": tool.tool_id,
                "version": tool.version,
                "execution_provider": tool.execution_provider,
                "execution_target_ref": tool.execution_target_ref,
                "organization_id": str(context.organization_id),
                "actor_user_id": str(context.user_id),
                "arguments": request.arguments,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        fingerprint = hashlib.sha256(canonical.encode()).hexdigest()

        if self._execution_persistence is None:
            existing = await self._idempotency.get(request.idempotency_key)
            if existing:
                if existing.fingerprint != fingerprint:
                    return ToolExecutionResult(
                        request_id=context.request_id,
                        status=ExecutionStatus.REJECTED,
                        error_code="IDEMPOTENCY_CONFLICT",
                    )
                if existing.response:
                    return _restore_validated_replay(
                        existing.response,
                        request_id=context.request_id,
                        output_schema=tool.output_schema,
                    )
                return ToolExecutionResult(
                    request_id=context.request_id,
                    status=ExecutionStatus.ACCEPTED,
                    message="An execution with this idempotency key is already in progress",
                )

        if tool.approval_required or tool.risk_level in {RiskLevel.HIGH, RiskLevel.CRITICAL}:
            approval = None
            if request.approval_id is not None:
                if self._execution_persistence is not None:
                    approval = await self._execution_persistence.get_approval(
                        organization_id=context.organization_id,
                        approval_id=request.approval_id,
                    )
                else:
                    approval = await self._approvals.get_valid(request.approval_id)

            if not validate_approval(
                approval,
                organization_id=context.organization_id,
                request_id=context.request_id,
                requester_id=context.user_id,
                payload_fingerprint=fingerprint,
                tool_id=tool.tool_id,
                tool_version=tool.version,
            ):
                approval_id = None
                if self._execution_persistence is not None and request.approval_id is None:
                    approval_id = await self._execution_persistence.create_approval_request(
                        organization_id=context.organization_id,
                        request_id=context.request_id,
                        requester_id=context.user_id,
                        tool_id=tool.tool_id,
                        tool_version=tool.version,
                        payload_fingerprint=fingerprint,
                        expires_at=datetime.now(UTC) + timedelta(minutes=15),
                        execution_snapshot={
                            "tool_id": tool.tool_id,
                            "tool_version": tool.version,
                            "arguments": request.arguments,
                            "idempotency_key": request.idempotency_key,
                        },
                    )
                return ToolExecutionResult(
                    request_id=context.request_id,
                    status=ExecutionStatus.AWAITING_APPROVAL,
                    error_code="APPROVAL_REQUIRED",
                    approval_id=approval_id,
                )

            if self._execution_persistence is not None:
                snapshot = await self._execution_persistence.get_approval_execution_snapshot(
                    organization_id=context.organization_id,
                    approval_id=approval.approval_id,
                    requester_id=context.user_id,
                    tool_id=tool.tool_id,
                    tool_version=tool.version,
                    payload_fingerprint=fingerprint,
                )
                expected_snapshot = {
                    "tool_id": tool.tool_id,
                    "tool_version": tool.version,
                    "arguments": request.arguments,
                    "idempotency_key": request.idempotency_key,
                }
                if snapshot != expected_snapshot:
                    return ToolExecutionResult(
                        request_id=context.request_id,
                        status=ExecutionStatus.REJECTED,
                        error_code="APPROVAL_SNAPSHOT_MISMATCH",
                    )

        payload = {
            "contract_version": "1.2",
            "request_id": str(context.request_id),
            "trace_id": str(context.trace_id),
            "organization_id": str(context.organization_id),
            "actor": {"user_id": str(context.user_id), "role": context.role},
            "tool": {
                "tool_id": tool.tool_id,
                "version": tool.version,
                "execution_provider": tool.execution_provider,
                "execution_target_ref": tool.execution_target_ref,
            },
            "input": request.arguments,
            "execution": {
                "idempotency_key": request.idempotency_key,
                "approval_id": str(request.approval_id) if request.approval_id else None,
            },
        }

        try:
            self._sandbox.validate_request(payload)
        except SandboxViolation:
            return ToolExecutionResult(
                request_id=context.request_id,
                status=ExecutionStatus.REJECTED,
                error_code="SANDBOX_REQUEST_REJECTED",
            )

        lease_token = None
        if self._execution_persistence is not None:
            reservation = await self._execution_persistence.reserve_idempotency(
                organization_id=context.organization_id,
                idempotency_key=request.idempotency_key,
                request_id=str(context.request_id),
                payload_fingerprint=fingerprint,
            )
            if reservation.outcome == ReservationOutcome.CONFLICT:
                return ToolExecutionResult(
                    request_id=context.request_id,
                    status=ExecutionStatus.REJECTED,
                    error_code="IDEMPOTENCY_CONFLICT",
                )
            if reservation.outcome == ReservationOutcome.REPLAYED:
                if reservation.response is None:
                    return ToolExecutionResult(
                        request_id=context.request_id,
                        status=ExecutionStatus.FAILED,
                        error_code="IDEMPOTENCY_REPLAY_INVALID",
                    )
                return _restore_validated_replay(
                    reservation.response,
                    request_id=context.request_id,
                    output_schema=tool.output_schema,
                )
            if reservation.outcome == ReservationOutcome.ACQUIRED:
                lease_token = reservation.lease_token
                if lease_token is None:
                    return ToolExecutionResult(
                        request_id=context.request_id,
                        status=ExecutionStatus.FAILED,
                        error_code="IDEMPOTENCY_LEASE_INVALID",
                    )
            if reservation.outcome == ReservationOutcome.IN_PROGRESS:
                return ToolExecutionResult(
                    request_id=context.request_id,
                    status=ExecutionStatus.ACCEPTED,
                    message="An execution with this idempotency key is already in progress",
                )
        elif not await self._idempotency.reserve(request.idempotency_key, fingerprint):
            return ToolExecutionResult(
                request_id=context.request_id,
                status=ExecutionStatus.ACCEPTED,
                message="An execution with this idempotency key is already in progress",
            )

        try:
            result = ExecutorResult.model_validate(await self._executor.execute(payload))
            self._sandbox.validate_response(result)
            if result.status not in {"succeeded", "failed", "accepted"}:
                raise ValueError("Unsupported executor status")
            if result.status == "succeeded" and result.result is None:
                raise ValueError("Executor reported success without a result payload")
            if result.status == "succeeded" and tool.output_schema:
                validate(instance=result.result, schema=tool.output_schema)
            final = ToolExecutionResult(
                request_id=context.request_id,
                status=ExecutionStatus(result.status),
                result=result.result,
                error_code=result.error_code,
                message=result.message,
                external_execution_id=result.execution_id,
            )
        except Exception:  # noqa: BLE001
            # The executor call may have reached a side-effecting provider even
            # when the response is lost, malformed, or locally rejected. Do not
            # publish a terminal failure or permit an automatic replay here.
            final = ToolExecutionResult(
                request_id=context.request_id,
                status=ExecutionStatus.ACCEPTED,
                error_code="EXECUTOR_OUTCOME_UNKNOWN",
                message=(
                    "The provider outcome could not be verified. "
                    "Do not retry this operation until it is reconciled."
                ),
            )

        response = final.model_dump(mode="json")
        if self._execution_persistence is not None:
            if final.status in {ExecutionStatus.SUCCEEDED, ExecutionStatus.FAILED}:
                persisted = await self._execution_persistence.complete_idempotency(
                    organization_id=context.organization_id,
                    idempotency_key=request.idempotency_key,
                    payload_fingerprint=fingerprint,
                    lease_token=lease_token,
                    status=final.status.value,
                    response=response,
                )
                if not persisted:
                    return ToolExecutionResult(
                        request_id=context.request_id,
                        status=ExecutionStatus.ACCEPTED,
                        error_code="IDEMPOTENCY_LEASE_LOST",
                        message="The execution lease was reclaimed; this worker cannot publish a final result",
                    )
        else:
            await self._idempotency.complete(request.idempotency_key, response)
        return final
