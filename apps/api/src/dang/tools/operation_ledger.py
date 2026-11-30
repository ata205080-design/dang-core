from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from dang.integrations.supabase_rest import SupabaseRestClient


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


def canonical_operation_fingerprint(
    *,
    organization_id: UUID,
    actor_user_id: UUID,
    operation_type: str,
    payload: dict[str, Any],
    version: int = 1,
) -> str:
    if not 1 <= version <= 10:
        raise ValueError("Fingerprint version must be between 1 and 10")
    if not operation_type or not operation_type.strip() or len(operation_type.strip()) > 128:
        raise ValueError("Operation type must contain between 1 and 128 characters")
    if not isinstance(payload, dict):
        raise TypeError("Operation payload must be an object")
    canonical = json.dumps(
        {
            "fingerprint_version": version,
            "organization_id": str(organization_id),
            "actor_user_id": str(actor_user_id),
            "operation_type": operation_type.strip(),
            "payload": payload,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


class OperationOutcome(StrEnum):
    ACCEPTED = "accepted"
    REPLAYED = "replayed"
    CONFLICT = "conflict"


class OperationClaimOutcome(StrEnum):
    ACQUIRED = "acquired"
    NOT_FOUND = "not_found"
    NOT_CLAIMABLE = "not_claimable"
    FINAL_FAILURE = "final_failure"
    UNKNOWN_OUTCOME = "unknown_outcome"


@dataclass(frozen=True)
class OperationAcceptance:
    outcome: OperationOutcome
    operation_id: UUID | None = None
    status: str | None = None
    result: dict[str, Any] | None = None
    error_code: str | None = None
    created: bool = False


@dataclass(frozen=True)
class OperationLease:
    outcome: OperationClaimOutcome
    operation_id: UUID | None = None
    organization_id: UUID | None = None
    actor_user_id: UUID | None = None
    operation_type: str | None = None
    idempotency_key: str | None = None
    status: str | None = None
    next_attempt_at: datetime | None = None
    lease_token: UUID | None = None
    lease_generation: int | None = None
    lease_worker_id: str | None = None
    lease_expires_at: datetime | None = None
    attempt_count: int | None = None
    payload: dict[str, Any] | None = None


@dataclass(frozen=True)
class OutboxLease:
    outbox_id: UUID
    organization_id: UUID
    operation_id: UUID
    event_type: str
    payload: dict[str, Any]
    lease_token: UUID
    attempt_count: int
    lease_expires_at: datetime


class SupabaseOperationLedger:
    """Service-role adapter for the transactional operation ledger and outbox."""

    def __init__(self, client: SupabaseRestClient) -> None:
        self._client = client

    @staticmethod
    def _datetime(value: object, field: str) -> datetime:
        if not isinstance(value, str):
            raise TypeError(f"{field} must be an ISO timestamp")
        return datetime.fromisoformat(value.replace("Z", "+00:00"))

    async def accept(
        self,
        *,
        organization_id: UUID,
        actor_user_id: UUID,
        operation_type: str,
        idempotency_key: str,
        request_fingerprint_version: int,
        request_fingerprint: str,
        request_id: str,
        payload: dict[str, Any],
        max_attempts: int = 5,
    ) -> OperationAcceptance:
        response = await self._client.rpc(
            "accept_agent_operation",
            {
                "p_organization_id": str(organization_id),
                "p_actor_user_id": str(actor_user_id),
                "p_operation_type": operation_type.strip(),
                "p_idempotency_key": idempotency_key.strip(),
                "p_request_fingerprint_version": request_fingerprint_version,
                "p_request_fingerprint": request_fingerprint,
                "p_request_id": request_id,
                "p_payload": payload,
                "p_max_attempts": max_attempts,
            },
        )
        if not isinstance(response, dict):
            raise TypeError("Operation acceptance RPC returned an invalid response")
        try:
            outcome = OperationOutcome(response["outcome"])
        except (KeyError, ValueError) as exc:
            raise ValueError("Operation acceptance RPC returned an unknown outcome") from exc
        operation_id = UUID(response["operation_id"]) if response.get("operation_id") else None
        if (
            outcome in {OperationOutcome.ACCEPTED, OperationOutcome.REPLAYED}
            and operation_id is None
        ):
            raise ValueError("Accepted or replayed operation is missing its identifier")
        result = response.get("result")
        if result is not None and not isinstance(result, dict):
            raise TypeError("Operation replay result must be an object")
        return OperationAcceptance(
            outcome=outcome,
            operation_id=operation_id,
            status=response.get("status"),
            result=result,
            error_code=response.get("error_code"),
            created=response.get("created") is True,
        )

    async def claim_outbox(
        self, *, worker_id: str, limit: int = 25, lease_seconds: int = 60
    ) -> list[OutboxLease]:
        response = await self._client.rpc(
            "claim_agent_outbox",
            {
                "p_worker_id": worker_id,
                "p_limit": limit,
                "p_lease_seconds": lease_seconds,
            },
        )
        if not isinstance(response, list):
            raise TypeError("Outbox claim RPC must return a list")
        leases: list[OutboxLease] = []
        for row in response:
            if not isinstance(row, dict) or not isinstance(row.get("payload"), dict):
                raise TypeError("Outbox claim RPC returned an invalid row")
            leases.append(
                OutboxLease(
                    outbox_id=UUID(row["id"]),
                    organization_id=UUID(row["organization_id"]),
                    operation_id=UUID(row["operation_id"]),
                    event_type=row["event_type"],
                    payload=row["payload"],
                    lease_token=UUID(row["lease_token"]),
                    attempt_count=int(row["attempt_count"]),
                    lease_expires_at=self._datetime(row["lease_expires_at"], "lease_expires_at"),
                )
            )
        return leases

    async def renew_outbox_lease(
        self, *, outbox_id: UUID, lease_token: UUID, lease_seconds: int = 60
    ) -> bool:
        result = await self._client.rpc(
            "renew_agent_outbox_lease",
            {
                "p_outbox_id": str(outbox_id),
                "p_lease_token": str(lease_token),
                "p_lease_seconds": lease_seconds,
            },
        )
        if not isinstance(result, bool):
            raise TypeError("Outbox lease renewal RPC returned a non-boolean result")
        return result

    async def complete_outbox(self, *, outbox_id: UUID, lease_token: UUID) -> bool:
        result = await self._client.rpc(
            "complete_agent_outbox",
            {"p_outbox_id": str(outbox_id), "p_lease_token": str(lease_token)},
        )
        if not isinstance(result, bool):
            raise TypeError("Outbox completion RPC returned a non-boolean result")
        return result

    async def fail_outbox(
        self,
        *,
        outbox_id: UUID,
        lease_token: UUID,
        error_code: str,
        retry_delay_seconds: int = 30,
        max_attempts: int = 24,
    ) -> str | None:
        result = await self._client.rpc(
            "fail_agent_outbox",
            {
                "p_outbox_id": str(outbox_id),
                "p_lease_token": str(lease_token),
                "p_error_code": error_code,
                "p_retry_delay_seconds": retry_delay_seconds,
                "p_max_attempts": max_attempts,
            },
        )
        if result not in {"pending", "dead_letter", None}:
            raise ValueError("Outbox failure RPC returned an invalid status")
        return result

    async def claim_operation(
        self,
        *,
        organization_id: UUID,
        operation_id: UUID,
        worker_id: str,
        lease_seconds: int = 60,
    ) -> OperationLease:
        response = await self._client.rpc(
            "claim_agent_operation",
            {
                "p_organization_id": str(organization_id),
                "p_operation_id": str(operation_id),
                "p_worker_id": worker_id,
                "p_lease_seconds": lease_seconds,
            },
        )
        if not isinstance(response, dict):
            raise TypeError("Operation claim RPC returned an invalid response")
        try:
            outcome = OperationClaimOutcome(response["outcome"])
        except (KeyError, ValueError) as exc:
            raise ValueError("Operation claim RPC returned an unknown outcome") from exc
        payload = response.get("payload")
        if payload is not None and not isinstance(payload, dict):
            raise TypeError("Claimed operation payload must be an object")
        lease = OperationLease(
            outcome=outcome,
            operation_id=UUID(response["operation_id"]) if response.get("operation_id") else None,
            organization_id=(
                UUID(response["organization_id"]) if response.get("organization_id") else None
            ),
            actor_user_id=(
                UUID(response["actor_user_id"]) if response.get("actor_user_id") else None
            ),
            operation_type=response.get("operation_type"),
            idempotency_key=response.get("idempotency_key"),
            status=response.get("status"),
            next_attempt_at=(
                self._datetime(response["next_attempt_at"], "next_attempt_at")
                if response.get("next_attempt_at") else None
            ),
            lease_token=UUID(response["lease_token"]) if response.get("lease_token") else None,
            lease_generation=response.get("lease_generation"),
            lease_worker_id=response.get("lease_worker_id"),
            lease_expires_at=(
                self._datetime(response["lease_expires_at"], "lease_expires_at")
                if response.get("lease_expires_at") else None
            ),
            attempt_count=response.get("attempt_count"),
            payload=payload,
        )
        if outcome == OperationClaimOutcome.ACQUIRED and (
            lease.operation_id is None
            or lease.organization_id is None
            or lease.actor_user_id is None
            or lease.operation_type is None
            or lease.idempotency_key is None
            or lease.lease_token is None
            or lease.lease_generation is None
            or lease.lease_worker_id is None
            or lease.lease_expires_at is None
            or lease.payload is None
        ):
            raise ValueError("Acquired operation lease is incomplete")
        return lease

    async def renew_operation_lease(
        self,
        *,
        organization_id: UUID,
        operation_id: UUID,
        worker_id: str,
        lease_token: UUID,
        lease_generation: int,
        lease_seconds: int = 60,
    ) -> datetime | None:
        response = await self._client.rpc(
            "renew_agent_operation_lease",
            {
                "p_organization_id": str(organization_id),
                "p_operation_id": str(operation_id),
                "p_worker_id": worker_id,
                "p_lease_token": str(lease_token),
                "p_lease_generation": lease_generation,
                "p_lease_seconds": lease_seconds,
            },
        )
        if not isinstance(response, dict):
            raise TypeError("Operation lease renewal RPC returned an invalid response")
        if response.get("outcome") == "lost":
            return None
        if response.get("outcome") != "acquired":
            raise ValueError("Operation lease renewal RPC returned an unknown outcome")
        if response.get("lease_generation") != lease_generation:
            raise ValueError("Operation lease generation changed during renewal")
        expires_at = self._datetime(response.get("lease_expires_at"), "lease_expires_at")
        if expires_at.tzinfo is None or expires_at.utcoffset() is None:
            raise ValueError("Operation lease renewal expiry must be timezone-aware")
        if expires_at <= datetime.now(UTC):
            raise ValueError("Operation lease renewal expiry must be in the future")
        return expires_at

    async def reconcile_expired_operations(self, *, limit: int = 100) -> int:
        result = await self._client.rpc(
            "reconcile_expired_agent_operations",
            {"p_limit": limit},
        )
        if not isinstance(result, int) or isinstance(result, bool):
            raise TypeError("Expired operation reconciliation RPC returned a non-integer result")
        return result

    async def get_status(
        self,
        *,
        organization_id: UUID,
        operation_id: UUID,
        access_token: str,
    ) -> dict[str, Any] | None:
        if not access_token or any(char.isspace() for char in access_token):
            raise ValueError("A verified user access token is required")
        response = await self._client.rpc(
            "get_agent_operation_status",
            {
                "p_organization_id": str(organization_id),
                "p_operation_id": str(operation_id),
            },
            access_token=access_token,
        )
        if response is None:
            return None
        if not isinstance(response, dict):
            raise TypeError("Operation status RPC returned an invalid response")
        expected_fields = {
            "operation_id",
            "request_id",
            "status",
            "result",
            "error_code",
            "created_at",
            "updated_at",
            "completed_at",
        }
        if set(response) != expected_fields:
            raise ValueError("Operation status RPC returned an unexpected field set")
        try:
            returned_id = UUID(response["operation_id"])
        except (TypeError, ValueError) as exc:
            raise ValueError("Operation status RPC returned an invalid operation ID") from exc
        if returned_id != operation_id:
            raise ValueError("Operation status RPC returned a different operation")
        if response["status"] not in {
            "accepted",
            "running",
            "succeeded",
            "retryable_failure",
            "final_failure",
            "cancelled",
            "unknown_outcome",
        }:
            raise ValueError("Operation status RPC returned an unsupported status")
        if not isinstance(response["request_id"], str) or not response["request_id"]:
            raise ValueError("Operation status RPC returned an invalid request ID")
        if response["result"] is not None and not isinstance(response["result"], dict):
            raise TypeError("Operation status result must be an object or null")
        if _contains_sensitive_result_key(response["result"]):
            raise ValueError("Operation status result contains a sensitive field")
        if response["error_code"] is not None and not isinstance(response["error_code"], str):
            raise TypeError("Operation status error code must be a string or null")
        for field in ("created_at", "updated_at"):
            if not isinstance(response[field], str):
                raise TypeError(f"Operation status {field} must be a timestamp")
        if response["completed_at"] is not None and not isinstance(response["completed_at"], str):
            raise TypeError("Operation status completed_at must be a timestamp or null")
        return {
            **response,
            "operation_id": str(returned_id),
        }

    async def resolve_unknown_operation(
        self,
        *,
        organization_id: UUID,
        operation_id: UUID,
        resolver_user_id: UUID,
        resolution: str,
        reason: str,
        result: dict[str, Any] | None = None,
    ) -> bool:
        if resolution not in {"succeeded", "final_failure", "cancelled"}:
            raise ValueError("Unknown outcomes can only be resolved to a terminal state")
        if not reason.strip() or len(reason.strip()) > 1000:
            raise ValueError("Resolution reason must contain between 1 and 1000 characters")
        saved = await self._client.rpc(
            "resolve_unknown_agent_operation",
            {
                "p_organization_id": str(organization_id),
                "p_operation_id": str(operation_id),
                "p_resolver_user_id": str(resolver_user_id),
                "p_resolution": resolution,
                "p_result": result,
                "p_reason": reason.strip(),
            },
        )
        if not isinstance(saved, bool):
            raise TypeError("Unknown-outcome resolution RPC returned a non-boolean result")
        return saved

    async def complete_operation(
        self,
        *,
        organization_id: UUID,
        operation_id: UUID,
        lease_token: UUID,
        lease_generation: int,
        status: str,
        result: dict[str, Any] | None = None,
        error_code: str | None = None,
        retry_delay_seconds: int = 30,
    ) -> bool:
        if status not in {
            "succeeded", "retryable_failure", "final_failure",
            "cancelled", "unknown_outcome",
        }:
            raise ValueError("Invalid terminal or retryable operation status")
        saved = await self._client.rpc(
            "complete_agent_operation",
            {
                "p_organization_id": str(organization_id),
                "p_operation_id": str(operation_id),
                "p_lease_token": str(lease_token),
                "p_lease_generation": lease_generation,
                "p_status": status,
                "p_result": result,
                "p_error_code": error_code,
                "p_retry_delay_seconds": retry_delay_seconds,
            },
        )
        if not isinstance(saved, bool):
            raise TypeError("Operation completion RPC returned a non-boolean result")
        return saved
