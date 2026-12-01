from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from dang.integrations.supabase_rest import SupabaseRestClient
from dang.tools.approvals import ApprovalRecord, ApprovalStatus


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
    checkpoint_snapshot: dict | None = None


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
        try:
            token = UUID(payload["lease_token"]) if payload.get("lease_token") else None
            worker_id = payload.get("worker_id")
            expires_at = (
                datetime.fromisoformat(payload["expires_at"])
                if payload.get("expires_at")
                else None
            )
        except (TypeError, ValueError) as exc:
            raise ValueError("Run lease RPC returned malformed token or expiry data") from exc
        if outcome == RunLeaseOutcome.ACQUIRED:
            if token is None or expires_at is None:
                raise ValueError("Acquired run lease is missing its fencing token or expiry")
            if not isinstance(worker_id, str) or not worker_id.strip():
                raise ValueError("Acquired run lease is missing its worker identity")
            if expires_at.tzinfo is None or expires_at.utcoffset() is None:
                raise ValueError("Acquired run lease expiry must be timezone-aware")
        checkpoint_snapshot = payload.get("snapshot")
        if checkpoint_snapshot is not None and not isinstance(checkpoint_snapshot, dict):
            raise ValueError("Run lease RPC returned a malformed checkpoint snapshot")
        return RunLease(
            outcome=outcome,
            run_id=run_id,
            lease_token=token,
            worker_id=worker_id,
            expires_at=expires_at,
            checkpoint_snapshot=checkpoint_snapshot,
        )

    async def create_or_get_run(
        self, *, organization_id: UUID, actor_id: UUID, request_id: UUID,
        request_fingerprint: str,
    ) -> dict:
        """Atomically create or replay an actor-bound durable run through its RPC."""
        if not all(isinstance(value, UUID) for value in (organization_id, actor_id, request_id)):
            raise ValueError("Durable run identity values must be UUIDs")
        if (
            not isinstance(request_fingerprint, str)
            or len(request_fingerprint) != 74
            or not request_fingerprint.startswith(("sha256:v1:", "sha256:v2:"))
            or any(char not in "0123456789abcdef" for char in request_fingerprint[10:])
        ):
            raise ValueError("Request fingerprint must be a versioned SHA-256 digest")
        result = await self._client.rpc(
            "create_or_get_agent_run",
            {
                "p_organization_id": str(organization_id),
                "p_actor_id": str(actor_id),
                "p_request_id": str(request_id),
                "p_request_fingerprint": request_fingerprint,
            },
        )
        if not isinstance(result, dict):
            raise TypeError("Durable run create-or-get RPC returned an invalid response")
        outcome = result.get("outcome")
        if not isinstance(outcome, str) or outcome not in {
            "created", "replayed", "conflict", "forbidden", "not_found"
        }:
            raise ValueError("Durable run create-or-get RPC returned an unknown outcome")
        if result["outcome"] in {"created", "replayed"}:
            required = (
                "run_id", "organization_id", "actor_id", "request_id",
                "request_fingerprint", "status",
            )
            if any(key not in result for key in required):
                raise ValueError("Durable run create-or-get RPC omitted required identity fields")
        return result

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

    async def suspend_run(
        self,
        *,
        organization_id: UUID,
        run_id: UUID,
        actor_id: UUID,
        request_id: UUID,
        worker_id: str,
        lease_token: UUID,
        state: str,
        checkpoint_version: int,
        snapshot: dict,
    ) -> bool:
        """Atomically persist a waiting checkpoint/status and release its lease."""
        if not all(
            isinstance(value, UUID)
            for value in (organization_id, run_id, actor_id, request_id, lease_token)
        ):
            raise ValueError("Run suspension identity and fencing values must be UUIDs")
        if not isinstance(worker_id, str) or not 1 <= len(worker_id.strip()) <= 128:
            raise ValueError("Worker ID must contain between 1 and 128 characters")
        if state not in {"waiting_for_approval", "waiting_for_user", "paused"}:
            raise ValueError("Invalid durable run suspension state")
        if not isinstance(checkpoint_version, int) or isinstance(checkpoint_version, bool):
            raise TypeError("Checkpoint version must be an integer")
        if checkpoint_version < 1:
            raise ValueError("Checkpoint version must be a positive integer")
        if checkpoint_version > 2147483647:
            raise ValueError("Checkpoint version is outside the PostgreSQL integer range")
        if not isinstance(snapshot, dict):
            raise TypeError("Run suspension snapshot must be a JSON object")
        snapshot_version = snapshot.get("version")
        if not isinstance(snapshot_version, int) or isinstance(snapshot_version, bool):
            raise TypeError("Run suspension snapshot version must be an integer")
        if snapshot_version < 1:
            raise ValueError("Run suspension snapshot version must be positive")
        if snapshot_version > 2147483647:
            raise ValueError("Run suspension snapshot version is outside the PostgreSQL integer range")
        identity = {
            "run_id": str(run_id),
            "organization_id": str(organization_id),
            "actor_id": str(actor_id),
            "request_id": str(request_id),
            "state": state,
            "checkpoint_version": checkpoint_version,
        }
        if any(snapshot.get(key) != value for key, value in identity.items()):
            raise ValueError("Run suspension snapshot identity does not match RPC arguments")
        result = await self._client.rpc(
            "suspend_agent_run",
            {
                "p_organization_id": str(organization_id),
                "p_run_id": str(run_id),
                "p_actor_id": str(actor_id),
                "p_request_id": str(request_id),
                "p_worker_id": worker_id.strip(),
                "p_lease_token": str(lease_token),
                "p_state": state,
                "p_checkpoint_version": checkpoint_version,
                "p_snapshot": snapshot,
            },
        )
        if not isinstance(result, bool):
            raise TypeError("Durable run suspension RPC returned a non-boolean result")
        return result

    async def resume_run(
        self,
        *,
        organization_id: UUID,
        run_id: UUID,
        actor_id: UUID,
        request_id: UUID,
        worker_id: str,
        lease_seconds: int,
        expected_checkpoint_version: int,
        expected_snapshot_version: int,
        idempotency_key: str,
    ) -> RunLease:
        """Resume only through the actor-, checkpoint-, and idempotency-fenced RPC."""
        if not all(
            isinstance(value, UUID)
            for value in (organization_id, run_id, actor_id, request_id)
        ):
            raise ValueError("Run resume identity values must be UUIDs")
        if not isinstance(worker_id, str) or not 1 <= len(worker_id.strip()) <= 128:
            raise ValueError("Worker ID must contain between 1 and 128 characters")
        if not 15 <= lease_seconds <= 300:
            raise ValueError("Run lease duration must be between 15 and 300 seconds")
        if (
            not isinstance(expected_checkpoint_version, int)
            or isinstance(expected_checkpoint_version, bool)
            or not 1 <= expected_checkpoint_version <= 2147483647
            or not isinstance(expected_snapshot_version, int)
            or isinstance(expected_snapshot_version, bool)
            or expected_snapshot_version < 0
            or expected_snapshot_version >= 2147483647
        ):
            raise ValueError("Run resume versions are invalid")
        if not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key.strip()) <= 200:
            raise ValueError("Resume idempotency key must contain 1 to 200 characters")
        payload = await self._client.rpc(
            "resume_agent_run",
            {
                "p_organization_id": str(organization_id),
                "p_run_id": str(run_id),
                "p_actor_id": str(actor_id),
                "p_request_id": str(request_id),
                "p_worker_id": worker_id.strip(),
                "p_lease_seconds": lease_seconds,
                "p_expected_checkpoint_version": expected_checkpoint_version,
                "p_expected_snapshot_version": expected_snapshot_version,
                "p_idempotency_key": idempotency_key.strip(),
            },
        )
        return self._parse_run_lease(payload, run_id)

    async def complete_run(
        self, *, organization_id: UUID, run_id: UUID, worker_id: str,
        lease_token: UUID, status: str, error_code: str | None = None,
        result_summary: str | None = None,
    ) -> bool:
        """Finish a run only for its current lease owner; the RPC releases that lease atomically."""
        if status not in {"succeeded", "failed", "blocked", "cancelled"}:
            raise ValueError("Run completion status must be succeeded, failed, blocked, or cancelled")
        if not isinstance(worker_id, str) or not 1 <= len(worker_id.strip()) <= 128:
            raise ValueError("Worker ID must contain between 1 and 128 characters")
        if not isinstance(lease_token, UUID):
            raise TypeError("Run completion requires a UUID fencing token")
        if error_code is not None and (
            not isinstance(error_code, str) or len(error_code) > 128
        ):
            raise ValueError("Run completion error code must not exceed 128 characters")
        if status == "succeeded" and error_code is not None:
            raise ValueError("Successful run completion cannot include an error code")
        if status != "succeeded" and (not isinstance(error_code, str) or not error_code.strip()):
            raise ValueError("Non-successful run completion requires an error code")
        if result_summary is not None and (
            not isinstance(result_summary, str) or len(result_summary) > 4000
        ):
            raise ValueError("Run result summary must not exceed 4000 characters")
        result = await self._client.rpc(
            "complete_agent_run",
            {
                "p_organization_id": str(organization_id),
                "p_run_id": str(run_id),
                "p_worker_id": worker_id.strip(),
                "p_lease_token": str(lease_token),
                "p_status": status,
                "p_error_code": error_code,
                "p_result_summary": result_summary,
            },
        )
        if not isinstance(result, bool):
            raise TypeError("Durable run completion RPC returned a non-boolean result")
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
        if type(step_index) is not int or step_index < 0:
            raise ValueError("Step index must be a non-negative integer")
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
        for index, step in enumerate(steps):
            if (
                not isinstance(step, dict)
                or type(step.get("step_index")) is not int
                or step["step_index"] != index
            ):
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

    async def get_approval_request_snapshot(
        self, *, organization_id: UUID, approval_id: UUID
    ) -> dict | None:
        """Read the immutable request binding for pending or decided approvals."""
        row = await self._client.select_one(
            "approval_execution_payloads",
            {
                "select": "execution_snapshot",
                "organization_id": f"eq.{organization_id}",
                "approval_id": f"eq.{approval_id}",
                "limit": "1",
            },
        )
        if row is None:
            return None
        snapshot = row.get("execution_snapshot")
        if not isinstance(snapshot, dict):
            raise TypeError("Stored approval request snapshot is invalid")
        return snapshot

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
                "limit": "1",
            },
        )
        if row is None:
            return None
        try:
            approval_status = ApprovalStatus(row["status"])
            approver_id = UUID(row["approver_id"]) if row.get("approver_id") else None
            record = ApprovalRecord(
                approval_id=UUID(row["id"]),
                organization_id=UUID(row["organization_id"]),
                request_id=UUID(row["request_id"]),
                requester_id=UUID(row["requester_id"]),
                approver_id=approver_id,
                payload_fingerprint=row["payload_fingerprint"],
                tool_id=row["tool_key"],
                tool_version=row["tool_version"],
                approved=approval_status == ApprovalStatus.APPROVED,
                expires_at=datetime.fromisoformat(row["expires_at"]),
                status=approval_status,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Approval record returned an invalid lifecycle state or identity") from exc
        if record.organization_id != organization_id or record.approval_id != approval_id:
            raise ValueError("Approval record identity does not match the requested scope")
        return record
