from __future__ import annotations

from typing import Any
from uuid import UUID

import httpx

from dang.integrations.supabase_identity import (
    IdentityAuthorizationError,
    IdentityProviderUnavailableError,
    SupabaseIdentityProvider,
)
from dang.tools.contracts import (
    ExecutionStatus,
    ToolExecutionRequest,
    ToolExecutionResult,
    TrustedExecutionContext,
)
from dang.tools.dispatcher import ToolDispatcher
from dang.tools.operation_ledger import OperationLease
from dang.tools.operation_worker import OperationExecutionResult
from dang.tools.registry import ToolRegistry


class SupabaseToolOperationHandler:
    """Rebuilds trusted execution context and dispatches a claimed tool operation."""

    OPERATION_TYPE = "tool.execute.v1"
    _PAYLOAD_KEYS = frozenset(
        {"contract_version", "request_id", "trace_id", "tool", "input", "execution"}
    )

    def __init__(
        self,
        *,
        identity_provider: SupabaseIdentityProvider,
        registry: ToolRegistry,
        dispatcher: ToolDispatcher,
    ) -> None:
        self._identity_provider = identity_provider
        self._registry = registry
        self._dispatcher = dispatcher

    @staticmethod
    def _parse_payload(
        payload: dict[str, Any],
    ) -> tuple[UUID, UUID, str, str, str | None, str | None, str | None, dict, str, UUID | None]:
        if (
            not isinstance(payload, dict)
            or set(payload) != SupabaseToolOperationHandler._PAYLOAD_KEYS
        ):
            raise ValueError("Operation payload does not match the supported contract")
        contract_version = payload.get("contract_version")
        if contract_version not in {"1.0", "1.1", "1.2"}:
            raise ValueError("Operation payload contract version is unsupported")
        tool = payload.get("tool")
        execution = payload.get("execution")
        arguments = payload.get("input")
        expected_tool_keys = (
            {"tool_id", "version"}
            if contract_version == "1.0"
            else (
                {"tool_id", "version", "execution_provider", "workflow_id"}
                if contract_version == "1.1"
                else {
                    "tool_id",
                    "version",
                    "execution_provider",
                    "workflow_id",
                    "execution_target_ref",
                }
            )
        )
        if (
            not isinstance(tool, dict)
            or set(tool) != expected_tool_keys
            or not isinstance(execution, dict)
            or set(execution) != {"idempotency_key", "approval_id"}
            or not isinstance(arguments, dict)
        ):
            raise ValueError("Operation payload fields are invalid")
        tool_id = tool.get("tool_id")
        tool_version = tool.get("version")
        execution_provider = tool.get("execution_provider")
        workflow_id = tool.get("workflow_id")
        execution_target_ref = tool.get("execution_target_ref")
        idempotency_key = execution.get("idempotency_key")
        if (
            not isinstance(tool_id, str)
            or not tool_id
            or not isinstance(tool_version, str)
            or not tool_version
            or (
                contract_version in {"1.1", "1.2"}
                and (
                    not isinstance(execution_provider, str)
                    or execution_provider not in {"local", "api", "mcp", "n8n"}
                )
            )
            or (
                contract_version == "1.2"
                and execution_provider != "n8n"
                and (
                    not isinstance(execution_target_ref, str)
                    or not execution_target_ref
                    or len(execution_target_ref) > 128
                )
            )
            or (
                contract_version == "1.2"
                and execution_provider == "n8n"
                and execution_target_ref is not None
            )
            or (
                contract_version in {"1.1", "1.2"}
                and workflow_id is not None
                and (not isinstance(workflow_id, str) or not workflow_id)
            )
            or (
                contract_version in {"1.1", "1.2"}
                and execution_provider == "n8n"
                and not workflow_id
            )
            or not isinstance(idempotency_key, str)
            or not 16 <= len(idempotency_key) <= 200
        ):
            raise ValueError("Operation tool identity or idempotency key is invalid")
        try:
            request_id = UUID(str(payload["request_id"]))
            trace_id = UUID(str(payload["trace_id"]))
            approval_id = (
                UUID(str(execution["approval_id"]))
                if execution["approval_id"] is not None
                else None
            )
        except (TypeError, ValueError) as exc:
            raise ValueError("Operation request, trace, or approval identifier is invalid") from exc
        return (
            request_id,
            trace_id,
            tool_id,
            tool_version,
            execution_provider,
            workflow_id,
            execution_target_ref,
            arguments,
            idempotency_key,
            approval_id,
        )

    async def execute(self, operation: OperationLease) -> OperationExecutionResult:
        if (
            operation.outcome.value != "acquired"
            or operation.organization_id is None
            or operation.actor_user_id is None
            or operation.operation_type != self.OPERATION_TYPE
            or operation.payload is None
        ):
            return OperationExecutionResult(
                status="final_failure",
                error_code="OPERATION_IDENTITY_OR_TYPE_INVALID",
            )
        try:
            (
                request_id,
                trace_id,
                tool_id,
                tool_version,
                execution_provider,
                workflow_id,
                execution_target_ref,
                arguments,
                idempotency_key,
                approval_id,
            ) = self._parse_payload(operation.payload)
        except (TypeError, ValueError):
            return OperationExecutionResult(
                status="final_failure",
                error_code="OPERATION_PAYLOAD_INVALID",
            )
        if idempotency_key != operation.idempotency_key:
            return OperationExecutionResult(
                status="final_failure",
                error_code="OPERATION_IDEMPOTENCY_KEY_MISMATCH",
            )

        try:
            identity = await self._identity_provider.resolve_active_membership(
                organization_id=operation.organization_id,
                user_id=operation.actor_user_id,
            )
        except IdentityAuthorizationError:
            return OperationExecutionResult(
                status="final_failure",
                error_code="ACTOR_MEMBERSHIP_INACTIVE",
            )
        except IdentityProviderUnavailableError:
            return OperationExecutionResult(
                status="retryable_failure",
                error_code="IDENTITY_PROVIDER_UNAVAILABLE",
            )

        try:
            tool = await self._registry.get(identity.organization_id, tool_id)
        except (httpx.HTTPError, TimeoutError):
            return OperationExecutionResult(
                status="retryable_failure",
                error_code="TOOL_REGISTRY_UNAVAILABLE",
            )
        except Exception:  # noqa: BLE001
            return OperationExecutionResult(
                status="final_failure",
                error_code="TOOL_REGISTRY_INVALID",
            )
        if tool is None:
            return OperationExecutionResult(
                status="final_failure",
                error_code="TOOL_NOT_FOUND_OR_DISABLED",
            )
        if execution_provider is not None and (
            tool.execution_provider != execution_provider
            or tool.workflow_id != workflow_id
            or (
                operation.payload.get("contract_version") == "1.2"
                and tool.execution_target_ref != execution_target_ref
            )
        ):
            return OperationExecutionResult(
                status="final_failure",
                error_code="TOOL_EXECUTION_TARGET_CHANGED",
            )

        permissions = (
            {f"tool:{tool.tool_id}:execute"}
            if identity.role in tool.allowed_roles
            else set()
        )
        context = TrustedExecutionContext(
            request_id=request_id,
            trace_id=trace_id,
            organization_id=identity.organization_id,
            user_id=identity.user_id,
            role=identity.role,
            permissions=permissions,
        )
        try:
            request = ToolExecutionRequest(
                tool_id=tool_id,
                tool_version=tool_version,
                arguments=arguments,
                idempotency_key=idempotency_key,
                approval_id=approval_id,
            )
        except (TypeError, ValueError):
            return OperationExecutionResult(
                status="final_failure",
                error_code="OPERATION_EXECUTION_REQUEST_INVALID",
            )

        try:
            result: ToolExecutionResult = await self._dispatcher.dispatch(request, context)
        except Exception:  # noqa: BLE001
            # Dispatch may have crossed the external side-effect boundary. Without
            # a definitive result, quarantine rather than blindly execute again.
            return OperationExecutionResult(
                status="unknown_outcome",
                error_code="TOOL_DISPATCH_OUTCOME_UNKNOWN",
            )

        if result.status == ExecutionStatus.SUCCEEDED:
            return OperationExecutionResult(
                status="succeeded",
                result=result.result or {},
            )
        if result.status == ExecutionStatus.REJECTED:
            return OperationExecutionResult(
                status="final_failure",
                error_code=result.error_code or "TOOL_EXECUTION_REJECTED",
            )
        if result.status == ExecutionStatus.AWAITING_APPROVAL:
            return OperationExecutionResult(
                status="final_failure",
                error_code="APPROVAL_REVALIDATION_FAILED",
            )
        if (
            result.status == ExecutionStatus.FAILED
            and result.error_code == "PROVIDER_NOT_CONFIGURED"
        ):
            return OperationExecutionResult(
                status="final_failure",
                error_code="PROVIDER_NOT_CONFIGURED",
            )
        if result.status == ExecutionStatus.ACCEPTED:
            # Keep the provider execution reference for reconciliation. The
            # operation remains quarantined because acceptance is not proof
            # that the external business effect has completed.
            return OperationExecutionResult(
                status="unknown_outcome",
                result=(
                    {"workflow_execution_id": result.workflow_execution_id}
                    if result.workflow_execution_id is not None
                    else {}
                ),
                error_code=(
                    result.error_code
                    or "TOOL_EXECUTION_ACCEPTED_PENDING_RECONCILIATION"
                ),
            )
        if result.status == ExecutionStatus.FAILED:
            return OperationExecutionResult(
                status="unknown_outcome",
                error_code=result.error_code or "TOOL_EXECUTION_OUTCOME_UNKNOWN",
            )
        return OperationExecutionResult(
            status="unknown_outcome",
            error_code="TOOL_EXECUTION_STATUS_UNSUPPORTED",
        )
