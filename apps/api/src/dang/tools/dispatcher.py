from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import httpx
from jsonschema import ValidationError as JsonSchemaValidationError
from jsonschema import validate
from pydantic import ValidationError

from dang.tools.approvals import ApprovalStore, validate_approval
from dang.tools.contracts import (
    ExecutionStatus,
    ExternalExecutionUncertain,
    RiskLevel,
    ToolExecutionRequest,
    ToolExecutionResult,
    TrustedExecutionContext,
)
from dang.tools.idempotency import IdempotencyStore
from dang.tools.policy import PolicyDenied, authorize_tool
from dang.tools.registry import ToolRegistry
from dang.tools.supabase_execution_persistence import (
    ReservationOutcome,
    SupabaseExecutionPersistence,
)


class ToolExecutor(Protocol):
    async def execute(self, payload: dict[str, Any]) -> Any: ...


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
        return replay.model_copy(update={"request_id": request_id})
    except (ValidationError, JsonSchemaValidationError, ValueError, TypeError):
        return ToolExecutionResult(
            request_id=request_id,
            status=ExecutionStatus.FAILED,
            error_code="IDEMPOTENCY_REPLAY_INVALID",
        )


class _IdempotencyLeaseError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class ToolDispatcher:
    def __init__(
        self,
        *,
        registry: ToolRegistry,
        idempotency: IdempotencyStore,
        approvals: ApprovalStore,
        executor: ToolExecutor,
        execution_persistence: SupabaseExecutionPersistence | None = None,
    ) -> None:
        self._registry = registry
        self._idempotency = idempotency
        self._approvals = approvals
        self._executor = executor
        self._execution_persistence = execution_persistence

    async def _execute_with_idempotency_heartbeat(
        self, *, payload: dict[str, Any], timeout_seconds: int,
        organization_id, idempotency_key: str, payload_fingerprint: str,
        lease_token,
    ):
        if self._execution_persistence is None:
            execute_with_timeout = getattr(self._executor, "execute_with_timeout", None)
            if callable(execute_with_timeout):
                return await execute_with_timeout(payload, timeout_seconds=timeout_seconds)
            return await self._executor.execute(payload)

        async def execute():
            execute_with_timeout = getattr(self._executor, "execute_with_timeout", None)
            if callable(execute_with_timeout):
                return await execute_with_timeout(payload, timeout_seconds=timeout_seconds)
            return await self._executor.execute(payload)

        operation = asyncio.create_task(execute())

        async def heartbeat() -> None:
            while True:
                await asyncio.sleep(30)
                if operation.done():
                    return
                try:
                    renewed = await self._execution_persistence.renew_idempotency_lease(
                        organization_id=organization_id,
                        idempotency_key=idempotency_key,
                        payload_fingerprint=payload_fingerprint,
                        lease_token=lease_token,
                        lease_seconds=120,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    operation.cancel()
                    raise _IdempotencyLeaseError(
                        "IDEMPOTENCY_LEASE_UNCONFIRMED",
                        "The idempotency lease renewal could not be confirmed",
                    ) from exc
                if not renewed:
                    operation.cancel()
                    raise _IdempotencyLeaseError(
                        "IDEMPOTENCY_LEASE_LOST",
                        "The idempotency lease was reclaimed by another worker",
                    )

        renewal = asyncio.create_task(heartbeat())
        try:
            done, _ = await asyncio.wait(
                {operation, renewal},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if renewal in done:
                error = renewal.exception()
                if error is not None:
                    raise error
            return await operation
        finally:
            for task in (operation, renewal):
                if not task.done():
                    task.cancel()
            await asyncio.gather(operation, renewal, return_exceptions=True)

    async def resume_approved(
        self, *, approval_id, context: TrustedExecutionContext
    ) -> ToolExecutionResult:
        """Resume only the immutable execution snapshot approved for this requester."""
        if self._execution_persistence is None:
            return ToolExecutionResult(
                request_id=context.request_id,
                status=ExecutionStatus.REJECTED,
                error_code="APPROVAL_CONTINUATION_UNAVAILABLE",
            )

        approval = await self._execution_persistence.get_approval(
            organization_id=context.organization_id,
            approval_id=approval_id,
        )
        if approval is None or not validate_approval(
            approval,
            organization_id=context.organization_id,
            request_id=approval.request_id if approval is not None else context.request_id,
            requester_id=context.user_id,
            payload_fingerprint=approval.payload_fingerprint if approval is not None else "",
            tool_id=approval.tool_id if approval is not None else "",
            tool_version=approval.tool_version if approval is not None else "",
        ):
            return ToolExecutionResult(
                request_id=context.request_id,
                status=ExecutionStatus.REJECTED,
                error_code="APPROVAL_NOT_VALID_FOR_REQUESTER",
            )

        tool = await self._registry.get(context.organization_id, approval.tool_id)
        if tool is None or tool.version != approval.tool_version:
            return ToolExecutionResult(
                request_id=approval.request_id,
                status=ExecutionStatus.REJECTED,
                error_code="APPROVED_TOOL_NO_LONGER_AVAILABLE",
            )

        # Re-check current authorization before reading the private execution snapshot.
        permissions = set(context.permissions)
        if context.role in tool.allowed_roles:
            permissions.add(f"tool:{tool.tool_id}:execute")
        authorized_context = context.model_copy(update={"permissions": permissions})
        try:
            authorize_tool(tool, authorized_context)
        except PolicyDenied as exc:
            return ToolExecutionResult(
                request_id=approval.request_id,
                status=ExecutionStatus.REJECTED,
                error_code="POLICY_DENIED",
                message=str(exc),
            )

        snapshot = await self._execution_persistence.get_approval_execution_snapshot(
            organization_id=context.organization_id,
            approval_id=approval.approval_id,
            requester_id=context.user_id,
            tool_id=approval.tool_id,
            tool_version=approval.tool_version,
            payload_fingerprint=approval.payload_fingerprint,
        )
        if not isinstance(snapshot, dict) or set(snapshot) != {
            "tool_id", "tool_version", "arguments", "idempotency_key"
        }:
            return ToolExecutionResult(
                request_id=approval.request_id,
                status=ExecutionStatus.REJECTED,
                error_code="APPROVED_EXECUTION_SNAPSHOT_INVALID",
            )
        if (
            snapshot.get("tool_id") != approval.tool_id
            or snapshot.get("tool_version") != approval.tool_version
            or not isinstance(snapshot.get("arguments"), dict)
            or not isinstance(snapshot.get("idempotency_key"), str)
        ):
            return ToolExecutionResult(
                request_id=approval.request_id,
                status=ExecutionStatus.REJECTED,
                error_code="APPROVED_EXECUTION_SNAPSHOT_INVALID",
            )

        canonical = json.dumps(
            {
                "tool_id": approval.tool_id,
                "version": approval.tool_version,
                "organization_id": str(context.organization_id),
                "actor_user_id": str(context.user_id),
                "arguments": snapshot["arguments"],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        snapshot_fingerprint = hashlib.sha256(canonical.encode()).hexdigest()
        if snapshot_fingerprint != approval.payload_fingerprint:
            return ToolExecutionResult(
                request_id=approval.request_id,
                status=ExecutionStatus.REJECTED,
                error_code="APPROVED_EXECUTION_SNAPSHOT_MISMATCH",
            )

        try:
            request = ToolExecutionRequest(
                tool_id=snapshot["tool_id"],
                tool_version=snapshot["tool_version"],
                arguments=snapshot["arguments"],
                idempotency_key=snapshot["idempotency_key"],
                approval_id=approval.approval_id,
            )
        except (TypeError, ValueError):
            return ToolExecutionResult(
                request_id=approval.request_id,
                status=ExecutionStatus.REJECTED,
                error_code="APPROVED_EXECUTION_SNAPSHOT_INVALID",
            )

        execution_context = authorized_context.model_copy(
            update={"request_id": approval.request_id}
        )
        return await self.dispatch(request, execution_context)

    async def dispatch(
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
                if reservation.response is not None:
                    accepted = _restore_validated_replay(
                        reservation.response,
                        request_id=context.request_id,
                        output_schema=tool.output_schema,
                    )
                    if accepted.status == ExecutionStatus.ACCEPTED:
                        return accepted.model_copy(update={"request_id": context.request_id})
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

        payload = {
            "contract_version": "1.0",
            "request_id": str(context.request_id),
            "trace_id": str(context.trace_id),
            "organization_id": str(context.organization_id),
            "actor": {
                "user_id": str(context.user_id),
                "role": context.role,
                "verified": True,
                "tenant_id": str(context.organization_id),
            },
            "tool": {
                "tool_id": tool.tool_id,
                "version": tool.version,
                "workflow_id": tool.workflow_id,
            },
            "registry_resolution": {
                "verified": True,
                "source": "trusted_core_registry",
                "organization_id": str(context.organization_id),
                "tool_id": tool.tool_id,
                "tool_version": tool.version,
                "workflow_id": tool.workflow_id,
                "enabled": tool.enabled,
                "approved": True,
                "registry_record_id": (
                    str(tool.registry_record_id) if tool.registry_record_id else None
                ),
            },
            "input": request.arguments,
            "execution": {
                "idempotency_key": request.idempotency_key,
                "approval_id": str(request.approval_id) if request.approval_id else None,
            },
        }

        try:
            result = await self._execute_with_idempotency_heartbeat(
                payload=payload,
                timeout_seconds=tool.timeout_seconds,
                organization_id=context.organization_id,
                idempotency_key=request.idempotency_key,
                payload_fingerprint=fingerprint,
                lease_token=lease_token,
            )
            if result.status not in {"succeeded", "failed", "accepted"}:
                raise ValueError("Unsupported executor status")
            if result.status == "succeeded" and result.result is None:
                raise ExternalExecutionUncertain(
                    "Executor reported success without a result payload",
                    code="EXECUTOR_OUTPUT_MISSING",
                )
            if result.status == "succeeded" and tool.output_schema:
                try:
                    validate(instance=result.result, schema=tool.output_schema)
                except JsonSchemaValidationError as exc:
                    raise ExternalExecutionUncertain(
                        "External execution succeeded but its result did not match the registered output schema",
                        code="EXECUTOR_OUTPUT_SCHEMA_MISMATCH",
                    ) from exc
            accepted_without_reference = (
                result.status == "accepted"
                and (
                    not isinstance(result.execution_id, str)
                    or not result.execution_id.strip()
                )
            )
            final = ToolExecutionResult(
                request_id=context.request_id,
                status=ExecutionStatus(result.status),
                result=result.result,
                error_code=(
                    "EXTERNAL_EXECUTION_REFERENCE_MISSING"
                    if accepted_without_reference
                    else result.error_code
                ),
                message=(
                    "External execution may be active, but no execution ID was returned; "
                    "do not retry automatically and require manual reconciliation"
                    if accepted_without_reference
                    else result.message
                ),
                workflow_execution_id=(
                    None if accepted_without_reference else result.execution_id
                ),
            )
        except ExternalExecutionUncertain as exc:
            final = ToolExecutionResult(
                request_id=context.request_id,
                status=ExecutionStatus.ACCEPTED,
                error_code=exc.code,
                message=(
                    f"{exc}. Automatic retry is disabled until the external outcome "
                    "is reconciled."
                ),
            )
        except _IdempotencyLeaseError as exc:
            uncertain = ToolExecutionResult(
                request_id=context.request_id,
                status=ExecutionStatus.ACCEPTED,
                error_code=exc.code,
                message="Execution was stopped because lease ownership is uncertain; inspect the external outcome before retrying",
            )
            if self._execution_persistence is not None and lease_token is not None:
                try:
                    await self._execution_persistence.mark_idempotency_accepted(
                        organization_id=context.organization_id,
                        idempotency_key=request.idempotency_key,
                        payload_fingerprint=fingerprint,
                        lease_token=lease_token,
                        response=uncertain.model_dump(mode="json"),
                    )
                except Exception:
                    pass
            return uncertain
        except (
            httpx.HTTPError,
            JsonSchemaValidationError,
            ValidationError,
            ValueError,
            AttributeError,
            KeyError,
            TypeError,
        ):
            final = ToolExecutionResult(
                request_id=context.request_id,
                status=ExecutionStatus.FAILED,
                error_code="EXECUTOR_FAILURE",
            )
        except Exception:  # noqa: BLE001
            final = ToolExecutionResult(
                request_id=context.request_id,
                status=ExecutionStatus.FAILED,
                error_code="EXECUTOR_UNEXPECTED_FAILURE",
            )

        response = final.model_dump(mode="json")
        if self._execution_persistence is not None:
            if final.status == ExecutionStatus.ACCEPTED:
                try:
                    persisted = await self._execution_persistence.mark_idempotency_accepted(
                        organization_id=context.organization_id,
                        idempotency_key=request.idempotency_key,
                        payload_fingerprint=fingerprint,
                        lease_token=lease_token,
                        response=response,
                    )
                except Exception:  # noqa: BLE001
                    persisted = False
                if not persisted:
                    return ToolExecutionResult(
                        request_id=context.request_id,
                        status=ExecutionStatus.ACCEPTED,
                        error_code="IDEMPOTENCY_ACCEPTANCE_UNCONFIRMED",
                        message="External execution may be active, but acceptance persistence was not confirmed; the idempotency key must not be retried automatically",
                        workflow_execution_id=final.workflow_execution_id,
                    )
            elif final.status in {ExecutionStatus.SUCCEEDED, ExecutionStatus.FAILED}:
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
