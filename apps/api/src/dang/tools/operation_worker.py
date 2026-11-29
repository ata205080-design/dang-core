from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from dang.tools.operation_ledger import (
    OperationClaimOutcome,
    OperationLease,
    OutboxLease,
    SupabaseOperationLedger,
)


@dataclass(frozen=True)
class OperationExecutionResult:
    status: str
    result: dict[str, Any] | None = None
    error_code: str | None = None
    retry_delay_seconds: int = 30


class OperationHandler(Protocol):
    async def execute(self, operation: OperationLease) -> OperationExecutionResult: ...


@dataclass(frozen=True)
class OutboxBatchReport:
    claimed: int = 0
    succeeded: int = 0
    retry_scheduled: int = 0
    dead_lettered: int = 0
    quarantined: int = 0
    ignored: int = 0
    expired_operations_reconciled: int = 0


class OperationOutboxWorker:
    """Processes accepted operations without blind retries after ambiguous crashes."""

    _TERMINAL = {"succeeded", "final_failure", "cancelled", "unknown_outcome"}
    _ALLOWED_RESULTS = {
        "succeeded", "retryable_failure", "final_failure", "cancelled", "unknown_outcome"
    }

    def __init__(
        self,
        *,
        ledger: SupabaseOperationLedger,
        handler: OperationHandler,
        worker_id: str,
        retry_delay_seconds: int = 30,
    ) -> None:
        if not worker_id.strip() or len(worker_id.strip()) > 128:
            raise ValueError("Worker ID must contain between 1 and 128 characters")
        if not 1 <= retry_delay_seconds <= 86400:
            raise ValueError("Retry delay must be between 1 and 86400 seconds")
        self._ledger = ledger
        self._handler = handler
        self._worker_id = worker_id.strip()
        self._retry_delay_seconds = retry_delay_seconds

    async def run_once(self, *, limit: int = 25) -> OutboxBatchReport:
        if not 1 <= limit <= 100:
            raise ValueError("Batch limit must be between 1 and 100")
        reconciled = await self._ledger.reconcile_expired_operations(limit=min(limit * 4, 1000))
        events = await self._ledger.claim_outbox(worker_id=self._worker_id, limit=limit)
        succeeded = retry_scheduled = dead_lettered = quarantined = ignored = 0
        for event in events:
            outcome = await self._process_event(event)
            if outcome == "succeeded":
                succeeded += 1
            elif outcome == "retry_scheduled":
                retry_scheduled += 1
            elif outcome == "dead_lettered":
                dead_lettered += 1
            elif outcome == "quarantined":
                quarantined += 1
            else:
                ignored += 1
        return OutboxBatchReport(
            claimed=len(events),
            succeeded=succeeded,
            retry_scheduled=retry_scheduled,
            dead_lettered=dead_lettered,
            quarantined=quarantined,
            ignored=ignored,
            expired_operations_reconciled=reconciled,
        )

    async def _process_event(self, event: OutboxLease) -> str:
        raw_operation_id = event.payload.get("operation_id")
        try:
            operation_id = UUID(str(raw_operation_id))
        except (TypeError, ValueError):
            return await self._retry_event(event, "OUTBOX_OPERATION_ID_INVALID")

        operation = await self._ledger.claim_operation(
            organization_id=event.organization_id,
            operation_id=operation_id,
            worker_id=self._worker_id,
        )
        if operation.outcome in {
            OperationClaimOutcome.NOT_FOUND,
            OperationClaimOutcome.FINAL_FAILURE,
            OperationClaimOutcome.UNKNOWN_OUTCOME,
        }:
            ack_result = (
                "quarantined"
                if operation.outcome == OperationClaimOutcome.UNKNOWN_OUTCOME
                else "ignored"
            )
            return await self._ack_event(event, ack_result)

        if operation.outcome == OperationClaimOutcome.NOT_CLAIMABLE:
            if operation.status in self._TERMINAL or operation.status == "running":
                return await self._ack_event(event, "ignored")
            return await self._retry_event(event, "OPERATION_NOT_YET_CLAIMABLE")

        if operation.outcome != OperationClaimOutcome.ACQUIRED:
            return await self._retry_event(event, "OPERATION_CLAIM_UNEXPECTED_OUTCOME")

        try:
            execution = await self._handler.execute(operation)
        except Exception:  # noqa: BLE001
            saved = await self._ledger.complete_operation(
                organization_id=event.organization_id,
                operation_id=operation_id,
                lease_token=operation.lease_token,
                lease_generation=operation.lease_generation,
                status="unknown_outcome",
                error_code="HANDLER_OUTCOME_UNKNOWN",
            )
            if saved:
                return await self._ack_event(event, "quarantined")
            return await self._retry_event(event, "OPERATION_LEASE_LOST_AFTER_HANDLER_ERROR")

        if not 1 <= execution.retry_delay_seconds <= 86400:
            execution = OperationExecutionResult(
                status="unknown_outcome",
                error_code="HANDLER_RETURNED_INVALID_RETRY_DELAY",
            )

        if execution.status not in self._ALLOWED_RESULTS:
            execution = OperationExecutionResult(
                status="unknown_outcome",
                error_code="HANDLER_RETURNED_INVALID_STATUS",
            )

        saved = await self._ledger.complete_operation(
            organization_id=event.organization_id,
            operation_id=operation_id,
            lease_token=operation.lease_token,
            lease_generation=operation.lease_generation,
            status=execution.status,
            result=execution.result,
            error_code=execution.error_code,
            retry_delay_seconds=execution.retry_delay_seconds,
        )
        if not saved:
            return await self._retry_event(event, "OPERATION_LEASE_LOST_BEFORE_COMPLETION")
        if execution.status == "retryable_failure":
            return await self._retry_event(
                event,
                execution.error_code or "OPERATION_RETRYABLE_FAILURE",
                delay=execution.retry_delay_seconds,
            )
        if execution.status == "unknown_outcome":
            return await self._ack_event(event, "quarantined")
        return await self._ack_event(event, "succeeded")

    async def _ack_event(self, event: OutboxLease, result: str) -> str:
        completed = await self._ledger.complete_outbox(
            outbox_id=event.outbox_id, lease_token=event.lease_token
        )
        return result if completed else "ignored"

    async def _retry_event(
        self, event: OutboxLease, error_code: str, *, delay: int | None = None
    ) -> str:
        status = await self._ledger.fail_outbox(
            outbox_id=event.outbox_id,
            lease_token=event.lease_token,
            error_code=error_code,
            retry_delay_seconds=delay or self._retry_delay_seconds,
        )
        if status == "dead_letter":
            return "dead_lettered"
        return "retry_scheduled" if status == "pending" else "ignored"