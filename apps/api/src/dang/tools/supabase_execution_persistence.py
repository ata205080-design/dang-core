from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from dang.integrations.supabase_rest import SupabaseRestClient
from dang.tools.approvals import ApprovalRecord


class ReservationOutcome(StrEnum):
    ACQUIRED = "acquired"
    IN_PROGRESS = "in_progress"
    REPLAYED = "replayed"
    CONFLICT = "conflict"


class RunLeaseOutcome(StrEnum):
    ACQUIRED = "acquired"
    BUSY = "busy"
    NOT_FOUND = "not_found"
    NOT_CLAIMABLE = "not_claimable"
    LOST = "lost"


@dataclass(frozen=True)
class RunLease:
    outcome: RunLeaseOutcome
    run_id: UUID
    lease_token: UUID | None = None
    worker_id: str | None = None
    expires_at: datetime | None = None


@dataclass(frozen=True)
class ReservationResult:
    outcome: ReservationOutcome
    record_id: UUID | None = None
    lease_token: UUID | None = None
    response: dict | None = None


class SupabaseExecutionPersistence:
    """Durable approval, idempotency, run lease, and step persistence adapter."""

    def __init__(self, client: SupabaseRestClient) -> None:
        self._client = client

    @staticmethod
    def _parse_run_lease(payload: object, run_id: UUID) -> RunLease:
        if not isinstance(payload, dict):
            raise TypeError("Run lease RPC returned an invalid response")
        try:
            outcome = RunLeaseOutcome(payload["outcome"])
        except (KeyError, ValueError) as exc:
            raise ValueError("Run lease RPC returned an unknown outcome") from exc
        token = UUID(payload["lease_token"]) if payload.get("lease_token") else None
        worker_id = payload.get("worker_id")
        expires_at = (
            datetime.fromisoformat(payload["expires_at"])
            if payload.get("expires_at")
            else None
        )
        if outcome == RunLeaseOutcome.ACQUIRED and (token is None or expires_at is None):
            raise ValueError("Acquired run lease is missing its fencing token or expiry")
        return RunLease(
            outcome=outcome, run_id=run_id, lease_token=token,
            worker_id=worker_id, expires_at=expires_at,
        )

    async def claim_run(
        self, *, organization_id: UUID, run_id: UUID, worker_id: str,
        lease_seconds: int = 60,
    ) -> RunLease:
        if not 1 <= len(worker_id.strip()) <= 128:
            raise ValueError("Worker ID must contain between 1 and 128 characters")
        if not 15 <= lease_seconds <= 300:
            raise ValueError("Run lease duration must be between 15 and 300 seconds")
        payload = await self._client.rpc(
            "claim_agent_run",
            {
                "p_organization_id": str(organization_id),
                "p_run_id": str(run_id),
                "p_worker_id": worker_id.strip(),
                "p_lease_seconds": lease_seconds,
            },
        )
        return self._parse_run_lease(payload, run_id)

    async def renew_run_lease(
        self, *, organization_id: UUID, run_id: UUID, worker_id: str,
        lease_token: UUID, lease_seconds: int = 60,
    ) -> RunLease:
        if not 15 <= lease_seconds <= 300:
            raise ValueError("Run lease duration must be between 15 and 300 seconds")
        payload = await self._client.rpc(
            "renew_agent_run_lease",
            {
                "p_organization_id": str(organization_id),
                "p_run_id": str(run_id),
                "p_worker_id": worker_id,
                "p_lease_token": str(lease_token),
                "p_lease_seconds": lease_seconds,
            },
        )
        return self._parse_run_lease(payload, run_id)

    async def release_run_lease(
        self, *, organization_id: UUID, run_id: UUID, worker_id: str,
        lease_token: UUID,
    ) -> bool:
        result = await self._client.rpc(
            "release_agent_run_lease",
            {
                "p_organization_id": str(organization_id),
                "p_run_id": str(run_id),
                "p_worker_id": worker_id,
                "p_lease_token": str(lease_token),
            },
        )
        if not isinstance(result, bool):
            raise TypeError("Run lease release RPC returned a non-boolean result")
        return result

    async def reserve_idempotency(
        self, *, organization_id: UUID, idempotency_key: str,
        request_id: str, payload_fingerprint: str,
    ) -> ReservationResult:
        response = await self._client.rpc(
            "reserve_execution_idempotency",
            {
                "p_organization_id": str(organization_id),
                "p_idempotency_key": idempotency_key,
                "p_request_id": request_id,
                "p_payload_fingerprint": payload_fingerprint,
            },
        )
        if not isinstance(response, dict):
            raise TypeError("Idempotency RPC returned an invalid response")
        try:
            outcome = ReservationOutcome(response["outcome"])
        except (KeyError, ValueError) as exc:
            raise ValueError("Idempotency RPC returned an unknown outcome") from exc
        record_id = UUID(response["record_id"]) if response.get("record_id") else None
        lease_token = UUID(response["lease_token"]) if response.get("lease_token") else None
        if outcome == ReservationOutcome.ACQUIRED and lease_token is None:
            raise ValueError("Acquired idempotency reservation is missing its lease token")
        replay = response.get("response")
        if replay is not None and not isinstance(replay, dict):
            raise TypeError("Idempotency replay payload must be an object")
        return ReservationResult(outcome, record_id, lease_token, replay)

    async def renew_idempotency_lease(
        self, *, organization_id: UUID, idempotency_key: str,
        payload_fingerprint: str, lease_token: UUID, lease_seconds: int = 120,
    ) -> bool:
        if not 15 <= lease_seconds <= 300:
            raise ValueError("Idempotency lease duration must be between 15 and 300 seconds")
        result = await self._client.rpc(
            "renew_execution_idempotency_lease",
            {
                "p_organization_id": str(organization_id),
                "p_idempotency_key": idempotency_key,
                "p_payload_fingerprint": payload_fingerprint,
                "p_lease_token": str(lease_token),
                "p_lease_seconds": lease_seconds,
            },
        )
        if not isinstance(result, bool):
            raise TypeError("Idempotency lease renewal RPC returned a non-boolean result")
        return result

    async def mark_idempotency_accepted(
        self, *, organization_id: UUID, idempotency_key: str,
        payload_fingerprint: str, lease_token: UUID, response: dict,
    ) -> bool:
        if not isinstance(response, dict) or response.get("status") != "accepted":
            raise ValueError("Only an accepted executor response can be persisted")
        result = await self._client.rpc(
            "mark_execution_idempotency_accepted",
            {
                "p_organization_id": str(organization_id),
                "p_idempotency_key": idempotency_key,
                "p_payload_fingerprint": payload_fingerprint,
                "p_lease_token": str(lease_token),
                "p_response": response,
            },
        )
        if not isinstance(result, bool):
            raise TypeError("Idempotency acceptance RPC returned a non-boolean result")
        return result

    async def complete_idempotency(
        self, *, organization_id: UUID, idempotency_key: str,
        payload_fingerprint: str, lease_token: UUID, status: str, response: dict,
    ) -> bool:
        if status not in {"succeeded", "failed"}:
            raise ValueError("Only terminal execution states can be persisted")
        result = await self._client.rpc(
            "complete_execution_idempotency",
            {
                "p_organization_id": str(organization_id),
                "p_idempotency_key": idempotency_key,
                "p_payload_fingerprint": payload_fingerprint,
                "p_lease_token": str(lease_token),
                "p_status": status,
                "p_response": response,
            },
        )
        if not isinstance(result, bool):
            raise TypeError("Idempotency completion RPC returned a non-boolean result")
        return result

    async def record_run_step(
        self, *, organization_id: UUID, run_id: UUID, step_index: int,
        step_type: str, status: str, input_snapshot: dict,
        output_snapshot: dict | None = None, tool_key: str | None = None,
        workflow_id: str | None = None, idempotency_key: str | None = None,
        external_execution_id: str | None = None, lease_token: UUID | None = None,
        error_code: str | None = None,
    ) -> bool:
        if step_index < 0:
            raise ValueError("Step index cannot be negative")
        if status not in {
            "pending", "running", "awaiting_approval", "succeeded", "failed", "skipped",
        }:
            raise ValueError("Invalid run step status")
        if not isinstance(input_snapshot, dict) or not isinstance(output_snapshot or {}, dict):
            raise TypeError("Run step snapshots must be objects")
        if workflow_id is not None and not 1 <= len(workflow_id) <= 128:
            raise ValueError("Workflow ID must contain between 1 and 128 characters")
        if external_execution_id is not None and not 1 <= len(external_execution_id) <= 256:
            raise ValueError("External execution ID must contain between 1 and 256 characters")
        result = await self._client.rpc(
            "record_agent_run_step",
            {
                "p_organization_id": str(organization_id),
                "p_run_id": str(run_id),
                "p_step_index": step_index,
                "p_step_type": step_type,
                "p_tool_key": tool_key,
                "p_workflow_id": workflow_id,
                "p_status": status,
                "p_input_snapshot": input_snapshot,
                "p_output_snapshot": output_snapshot or {},
                "p_idempotency_key": idempotency_key,
                "p_external_execution_id": external_execution_id,
                "p_lease_token": str(lease_token) if lease_token else None,
                "p_error_code": error_code,
            },
        )
        if not isinstance(result, bool):
            raise TypeError("Run step persistence RPC returned a non-boolean result")
        return result

    async def get_run_resume_state(
        self, *, organization_id: UUID, run_id: UUID
    ) -> dict | None:
        result = await self._client.rpc(
            "get_agent_run_resume_state",
            {"p_organization_id": str(organization_id), "p_run_id": str(run_id)},
        )
        if result is None:
            return None
        if not isinstance(result, dict) or not isinstance(result.get("steps"), list):
            raise TypeError("Run resume state RPC returned an invalid payload")
        steps = result["steps"]
        expected = list(range(len(steps)))
        actual = [step.get("step_index") for step in steps if isinstance(step, dict)]
        if actual != expected:
            raise ValueError("Run resume state contains non-contiguous or invalid steps")
        return result

    async def create_approval_request(
        self, *, organization_id: UUID, request_id: UUID, requester_id: UUID,
        tool_id: str, tool_version: str, payload_fingerprint: str,
        expires_at: datetime, execution_snapshot: dict,
    ) -> UUID:
        result = await self._client.rpc(
            "create_approval_request",
            {
                "p_organization_id": str(organization_id),
                "p_request_id": str(request_id),
                "p_requester_id": str(requester_id),
                "p_tool_key": tool_id,
                "p_tool_version": tool_version,
                "p_payload_fingerprint": payload_fingerprint,
                "p_expires_at": expires_at.isoformat(),
                "p_execution_snapshot": execution_snapshot,
            },
        )
        try:
            return UUID(str(result))
        except (TypeError, ValueError) as exc:
            raise ValueError("Approval creation RPC returned an invalid identifier") from exc

    async def get_approval_execution_snapshot(
        self, *, organization_id: UUID, approval_id: UUID, requester_id: UUID,
        tool_id: str, tool_version: str, payload_fingerprint: str,
    ) -> dict | None:
        result = await self._client.rpc(
            "get_approved_approval_execution_snapshot",
            {
                "p_organization_id": str(organization_id),
                "p_approval_id": str(approval_id),
                "p_requester_id": str(requester_id),
                "p_tool_key": tool_id,
                "p_tool_version": tool_version,
                "p_payload_fingerprint": payload_fingerprint,
            },
        )
        if result is None:
            return None
        if not isinstance(result, dict):
            raise TypeError("Stored approval execution snapshot is invalid")
        return result

    async def list_pending_approvals(
        self, *, access_token: str, limit: int = 25, offset: int = 0
    ) -> dict:
        if not 1 <= limit <= 100:
            raise ValueError("Approval inbox limit must be between 1 and 100")
        if offset < 0:
            raise ValueError("Approval inbox offset cannot be negative")
        result = await self._client.rpc(
            "list_pending_approval_requests",
            {"p_limit": limit, "p_offset": offset},
            access_token=access_token,
        )
        if not isinstance(result, dict):
            raise TypeError("Approval inbox RPC returned an invalid response")
        if not isinstance(result.get("items"), list) or not isinstance(result.get("total"), int):
            raise TypeError("Approval inbox RPC returned an invalid page")
        return result

    async def decide_approval_request(
        self, *, approval_id: UUID, decision: str, access_token: str,
        reason: str | None = None,
    ) -> dict:
        if decision not in {"approved", "rejected"}:
            raise ValueError("Decision must be approved or rejected")
        result = await self._client.rpc(
            "decide_approval_request",
            {"p_approval_id": str(approval_id), "p_decision": decision, "p_reason": reason},
            access_token=access_token,
        )
        if not isinstance(result, dict) or result.get("outcome") not in {
            "approved", "rejected", "expired"
        }:
            raise ValueError("Approval decision RPC returned an invalid response")
        return result

    async def get_approval(
        self, *, organization_id: UUID, approval_id: UUID
    ) -> ApprovalRecord | None:
        row = await self._client.select_one(
            "approval_requests",
            {
                "select": (
                    "id,organization_id,request_id,requester_id,approver_id,"
                    "payload_fingerprint,tool_key,tool_version,status,expires_at"
                ),
                "organization_id": f"eq.{organization_id}",
                "id": f"eq.{approval_id}",
                "status": "eq.approved",
                "limit": "1",
            },
        )
        if row is None or row.get("approver_id") is None:
            return None
        return ApprovalRecord(
            approval_id=UUID(row["id"]), organization_id=UUID(row["organization_id"]),
            request_id=UUID(row["request_id"]), requester_id=UUID(row["requester_id"]),
            approver_id=UUID(row["approver_id"]),
            payload_fingerprint=row["payload_fingerprint"], tool_id=row["tool_key"],
            tool_version=row["tool_version"], approved=row["status"] == "approved",
            expires_at=datetime.fromisoformat(row["expires_at"]),
        )
