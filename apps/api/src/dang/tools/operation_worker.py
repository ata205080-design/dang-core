from __future__ import annotations

import asyncio
import logging
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import UUID

from dang.tools.operation_ledger import (
    OperationClaimOutcome,
    OperationLease,
    OutboxLease,
    SupabaseOperationLedger,
)


logger = logging.getLogger(__name__)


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

    _TERMINAL = frozenset({"succeeded", "final_failure", "cancelled", "unknown_outcome"})
    _ALLOWED_RESULTS = frozenset({
        "succeeded", "retryable_failure", "final_failure", "cancelled", "unknown_outcome"
    })

    def __init__(
        self,
        *,
        ledger: SupabaseOperationLedger,
        handler: OperationHandler,
        worker_id: str,
        retry_delay_seconds: int = 30,
        lease_seconds: int = 60,
    ) -> None:
        if not worker_id.strip() or len(worker_id.strip()) > 128:
            raise ValueError("Worker ID must contain between 1 and 128 characters")
        if not 1 <= retry_delay_seconds <= 86400:
            raise ValueError("Retry delay must be between 1 and 86400 seconds")
        if not 15 <= lease_seconds <= 300:
            raise ValueError("Operation lease must be between 15 and 300 seconds")
        self._ledger = ledger
        self._handler = handler
        self._worker_id = worker_id.strip()
        self._retry_delay_seconds = retry_delay_seconds
        self._lease_seconds = lease_seconds

    async def run_once(self, *, limit: int = 25) -> OutboxBatchReport:
        if not 1 <= limit <= 100:
            raise ValueError("Batch limit must be between 1 and 100")
        reconciled = await self._ledger.reconcile_expired_operations(limit=min(limit * 4, 1000))
        claimed = 0
        succeeded = retry_scheduled = dead_lettered = quarantined = ignored = 0
        # Claim only immediately before processing. Claiming a whole batch and
        # executing it serially lets later delivery leases expire while queued.
        for _ in range(limit):
            events = await self._ledger.claim_outbox(
                worker_id=self._worker_id,
                limit=1,
                lease_seconds=self._lease_seconds,
            )
            if not events:
                break
            if len(events) != 1:
                raise RuntimeError("Outbox claim RPC exceeded the requested single-event limit")
            claimed += 1
            outcome = await self._process_event(events[0])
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
            claimed=claimed,
            succeeded=succeeded,
            retry_scheduled=retry_scheduled,
            dead_lettered=dead_lettered,
            quarantined=quarantined,
            ignored=ignored,
            expired_operations_reconciled=reconciled,
        )

    async def _process_event(self, event: OutboxLease) -> str:
        if event.event_type != "agent.operation.accepted":
            return await self._retry_event(event, "OUTBOX_EVENT_TYPE_UNSUPPORTED")
        raw_operation_id = event.payload.get("operation_id")
        if raw_operation_id is not None and str(raw_operation_id) != str(event.operation_id):
            return await self._retry_event(event, "OUTBOX_OPERATION_ID_MISMATCH")
        # The relational outbox foreign key is authoritative; never route work
        # using an untrusted JSON payload identifier.
        operation_id = event.operation_id

        operation = await self._ledger.claim_operation(
            organization_id=event.organization_id,
            operation_id=operation_id,
            worker_id=self._worker_id,
            lease_seconds=self._lease_seconds,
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
            if operation.status in self._TERMINAL:
                return await self._ack_event(event, "ignored")
            delay = self._retry_delay_seconds
            error_code = "OPERATION_NOT_YET_CLAIMABLE"
            if operation.status == "running":
                error_code = "OPERATION_ALREADY_RUNNING"
                if operation.lease_expires_at is not None:
                    remaining = (
                        operation.lease_expires_at - datetime.now(UTC)
                    ).total_seconds()
                    delay = max(1, math.ceil(remaining) + 1)
            elif operation.next_attempt_at is not None:
                remaining = (operation.next_attempt_at - datetime.now(UTC)).total_seconds()
                delay = max(1, math.ceil(remaining))
            return await self._retry_event(event, error_code, delay=delay)

        if operation.outcome != OperationClaimOutcome.ACQUIRED:
            return await self._retry_event(event, "OPERATION_CLAIM_UNEXPECTED_OUTCOME")

        lease_error = self._validate_claimed_operation(operation, event, operation_id)
        if lease_error is not None:
            # Do not execute until the database lease is proven to belong to
            # this worker and to the exact relational operation being handled.
            return await self._retry_event(event, lease_error)

        handler_task = asyncio.create_task(self._handler.execute(operation))
        heartbeat = asyncio.create_task(self._renew_operation_lease(operation, event))
        try:
            done, _ = await asyncio.wait(
                {handler_task, heartbeat},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if heartbeat in done:
                try:
                    await heartbeat
                except Exception:  # noqa: BLE001
                    handler_task.cancel()
                    try:
                        await handler_task
                    except asyncio.CancelledError:
                        pass
                    except Exception:  # noqa: BLE001
                        logger.warning("Operation handler raised while stopping after lease loss")
                    saved = await self._ledger.complete_operation(
                        organization_id=event.organization_id,
                        operation_id=operation_id,
                        lease_token=operation.lease_token,
                        lease_generation=operation.lease_generation,
                        status="unknown_outcome",
                        error_code="OPERATION_LEASE_LOST_DURING_EXECUTION",
                    )
                    if saved:
                        return await self._ack_event(event, "quarantined")
                    return await self._ack_event(event, "ignored")
                handler_task.cancel()
                try:
                    await handler_task
                except asyncio.CancelledError:
                    pass
                saved = await self._ledger.complete_operation(
                    organization_id=event.organization_id,
                    operation_id=operation_id,
                    lease_token=operation.lease_token,
                    lease_generation=operation.lease_generation,
                    status="unknown_outcome",
                    error_code="OPERATION_HEARTBEAT_STOPPED",
                )
                if saved:
                    return await self._ack_event(event, "quarantined")
                return await self._ack_event(event, "ignored")

            try:
                execution = handler_task.result()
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
                return await self._ack_event(event, "ignored")
        except asyncio.CancelledError:
            # asyncio.wait does not cancel child tasks when this worker is cancelled.
            # Stop the handler task explicitly, then quarantine the operation because
            # cancellation cannot prove that an external side effect did not happen.
            if not handler_task.done():
                handler_task.cancel()
            try:
                await handler_task
            except asyncio.CancelledError:
                pass
            except Exception:  # noqa: BLE001
                logger.warning("Operation handler raised during worker cancellation")
            try:
                saved = await self._ledger.complete_operation(
                    organization_id=event.organization_id,
                    operation_id=operation_id,
                    lease_token=operation.lease_token,
                    lease_generation=operation.lease_generation,
                    status="unknown_outcome",
                    error_code="WORKER_CANCELLED_DURING_EXECUTION",
                )
                if saved:
                    await self._ack_event(event, "quarantined")
            except Exception:  # noqa: BLE001
                # Preserve cancellation; lease expiry/reconciliation remains the fallback.
                logger.warning("Could not persist cancellation quarantine; lease reconciliation remains fallback")
            raise
        finally:
            if not heartbeat.done():
                heartbeat.cancel()
            try:
                await heartbeat
            except asyncio.CancelledError:
                pass
            except Exception:  # noqa: BLE001
                logger.warning("Operation heartbeat raised during worker cleanup")

        if execution.status not in self._ALLOWED_RESULTS:
            execution = OperationExecutionResult(
                status="unknown_outcome",
                error_code="HANDLER_RETURNED_INVALID_STATUS",
            )
        elif (
            not isinstance(execution.retry_delay_seconds, int)
            or isinstance(execution.retry_delay_seconds, bool)
            or not 1 <= execution.retry_delay_seconds <= 86400
        ):
            execution = OperationExecutionResult(
                status="unknown_outcome",
                error_code="HANDLER_RETURNED_INVALID_RETRY_DELAY",
            )
        elif execution.status == "succeeded" and not isinstance(execution.result, dict):
            execution = OperationExecutionResult(
                status="unknown_outcome",
                error_code="HANDLER_RETURNED_INVALID_SUCCESS_RESULT",
            )
        elif execution.result is not None and not isinstance(execution.result, dict):
            execution = OperationExecutionResult(
                status="unknown_outcome",
                error_code="HANDLER_RETURNED_INVALID_RESULT",
            )
        elif execution.result is not None and _contains_sensitive_result_key(execution.result):
            # The external side effect may already have happened. Do not persist
            # or retry a secret-bearing result; quarantine for safe inspection.
            execution = OperationExecutionResult(
                status="unknown_outcome",
                error_code="HANDLER_RESULT_CONTAINS_SENSITIVE_FIELD",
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
            # The handler may already have caused an external side effect. The
            # current lease owner/reconciler is authoritative; never redeliver blindly.
            return await self._ack_event(event, "ignored")
        if execution.status == "retryable_failure":
            return await self._retry_event(
                event,
                execution.error_code or "OPERATION_RETRYABLE_FAILURE",
                delay=execution.retry_delay_seconds,
            )
        if execution.status == "unknown_outcome":
            return await self._ack_event(event, "quarantined")
        return await self._ack_event(event, "succeeded")

    def _validate_claimed_operation(
        self,
        operation: OperationLease,
        event: OutboxLease,
        expected_operation_id: UUID,
    ) -> str | None:
        if (
            not isinstance(operation.operation_id, UUID)
            or operation.operation_id != expected_operation_id
            or not isinstance(operation.organization_id, UUID)
            or operation.organization_id != event.organization_id
            or not isinstance(operation.actor_user_id, UUID)
            or not isinstance(operation.operation_type, str)
            or not operation.operation_type.strip()
            or not isinstance(operation.idempotency_key, str)
            or not operation.idempotency_key.strip()
            or not isinstance(operation.payload, dict)
            or operation.status != "running"
            or operation.lease_worker_id != self._worker_id
        ):
            return "OPERATION_LEASE_IDENTITY_INVALID"

        if (
            not isinstance(operation.lease_token, UUID)
            or not isinstance(operation.lease_generation, int)
            or isinstance(operation.lease_generation, bool)
            or operation.lease_generation < 1
        ):
            return "OPERATION_LEASE_FENCE_INVALID"

        expires_at = operation.lease_expires_at
        if not isinstance(expires_at, datetime):
            return "OPERATION_LEASE_EXPIRY_INVALID"
        if expires_at.tzinfo is None or expires_at.utcoffset() is None:
            return "OPERATION_LEASE_EXPIRY_NOT_TIMEZONE_AWARE"
        if (expires_at - datetime.now(UTC)).total_seconds() <= max(
            5, self._lease_seconds // 3
        ):
            return "OPERATION_LEASE_EXPIRED_OR_TOO_CLOSE_TO_EXPIRY"
        return None

    async def _renew_operation_lease(
        self, operation: OperationLease, event: OutboxLease
    ) -> None:
        if (
            operation.operation_id is None
            or operation.organization_id is None
            or operation.lease_token is None
            or operation.lease_generation is None
        ):
            return
        interval = max(5, self._lease_seconds // 3)
        while True:
            await asyncio.sleep(interval)
            renewed = await self._ledger.renew_operation_lease(
                organization_id=operation.organization_id,
                operation_id=operation.operation_id,
                worker_id=self._worker_id,
                lease_token=operation.lease_token,
                lease_generation=operation.lease_generation,
                lease_seconds=self._lease_seconds,
            )
            if renewed is None:
                raise RuntimeError("Operation lease ownership was lost")
            outbox_renewed = await self._ledger.renew_outbox_lease(
                outbox_id=event.outbox_id,
                lease_token=event.lease_token,
                lease_seconds=self._lease_seconds,
            )
            if not outbox_renewed:
                raise RuntimeError("Outbox lease ownership was lost")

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