from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID


class WorkflowRpcClient(Protocol):
    async def rpc(self, function_name: str, payload: dict[str, Any]) -> Any: ...


@dataclass(frozen=True, slots=True)
class WorkflowRecoveryReport:
    retried_steps: int
    failed_steps: int
    quarantined_runs: int


_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_NODE_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,47}$")
_TRIGGER_REF = re.compile(r"^[A-Za-z0-9._:/@+-]{1,160}$")
_ERROR_CODE = re.compile(r"^[A-Z0-9_]{1,96}$")
_STEP_STATES = frozenset({"completed", "failed", "waiting", "unknown_outcome", "quarantined"})
_FAILURE_STATES = frozenset({"failed", "unknown_outcome", "quarantined"})


def _require_uuid(value: UUID, field: str) -> None:
    if not isinstance(value, UUID) or value.int == 0:
        raise ValueError(f"{field} must be a non-zero UUID")


class WorkflowPersistenceError(RuntimeError):
    """Raised when a workflow persistence RPC returns an invalid response."""


@dataclass(frozen=True, slots=True)
class WorkflowStepLease:
    lease_generation: int
    attempt: int
    lease_expires_at: datetime


def _scalar_uuid(value: Any, *, function_name: str) -> UUID:
    if isinstance(value, dict):
        value = value.get(function_name)
    if isinstance(value, list) and len(value) == 1:
        row = value[0]
        if isinstance(row, dict):
            value = row.get(function_name) or row.get("id")
    try:
        parsed = UUID(str(value))
        if parsed.int == 0:
            raise ValueError("empty UUID")
        return parsed
    except (TypeError, ValueError, AttributeError) as exc:
        raise WorkflowPersistenceError(
            f"{function_name} returned an invalid workflow identifier"
        ) from exc


def _one_row(value: Any, *, function_name: str) -> dict[str, Any]:
    if isinstance(value, list) and len(value) == 1 and isinstance(value[0], dict):
        return value[0]
    if isinstance(value, dict):
        return value
    raise WorkflowPersistenceError(f"{function_name} returned an invalid lease response")


class SupabaseWorkflowRepository:
    """Server-only adapter for the workflow RPC contract.

    The injected client must use the existing trusted server-side Supabase credential.
    No browser key or client-supplied tenant context belongs in this adapter.
    """

    def __init__(self, client: WorkflowRpcClient) -> None:
        self._client = client

    async def create_definition_version(
        self,
        *,
        organization_id: UUID,
        workflow_registry_id: UUID,
        version: int,
        definition: dict[str, Any],
        definition_digest: str,
        actor_user_id: UUID,
    ) -> UUID:
        _require_uuid(organization_id, "organization_id")
        _require_uuid(workflow_registry_id, "workflow_registry_id")
        _require_uuid(actor_user_id, "actor_user_id")
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise ValueError("version must be a positive integer")
        if (
            not isinstance(definition, dict)
            or not isinstance(definition_digest, str)
            or not _DIGEST.fullmatch(definition_digest)
        ):
            raise ValueError("definition and SHA-256 digest are required")
        result = await self._client.rpc(
            "create_workflow_definition_version",
            {
                "p_organization_id": str(organization_id),
                "p_workflow_registry_id": str(workflow_registry_id),
                "p_version": version,
                "p_definition": definition,
                "p_definition_digest": definition_digest,
                "p_actor_user_id": str(actor_user_id),
            },
        )
        return _scalar_uuid(result, function_name="create_workflow_definition_version")

    async def create_run(
        self,
        *,
        organization_id: UUID,
        workflow_registry_id: UUID,
        definition_version_id: UUID,
        trigger_kind: str,
        trigger_ref: str | None,
        actor_user_id: UUID | None,
        idempotency_key_hash: str,
        trigger_fingerprint: str,
        trigger_context_digest: str | None = None,
        sealed_input: str | None = None,
    ) -> UUID:
        _require_uuid(organization_id, "organization_id")
        _require_uuid(workflow_registry_id, "workflow_registry_id")
        _require_uuid(definition_version_id, "definition_version_id")
        if not isinstance(trigger_kind, str) or trigger_kind not in {"manual", "event"}:
            raise ValueError("trigger_kind must be manual or event")
        if trigger_kind == "manual" and actor_user_id is None:
            raise ValueError("manual runs require an actor")
        if actor_user_id is not None:
            _require_uuid(actor_user_id, "actor_user_id")
        if trigger_ref is not None and (not isinstance(trigger_ref, str) or not _TRIGGER_REF.fullmatch(trigger_ref)):
            raise ValueError("trigger_ref is invalid")
        if (
            not isinstance(idempotency_key_hash, str)
            or not isinstance(trigger_fingerprint, str)
            or not _DIGEST.fullmatch(idempotency_key_hash)
            or not _DIGEST.fullmatch(trigger_fingerprint)
        ):
            raise ValueError("idempotency and trigger fingerprints must be SHA-256 digests")
        if trigger_kind == "event" and trigger_context_digest is None:
            raise ValueError("event runs require a trigger context digest")
        if trigger_context_digest is not None and (
            not isinstance(trigger_context_digest, str)
            or not _DIGEST.fullmatch(trigger_context_digest)
        ):
            raise ValueError("trigger_context_digest must be a SHA-256 digest")
        rpc = "create_workflow_run"
        payload = {
            "p_organization_id": str(organization_id),
            "p_workflow_registry_id": str(workflow_registry_id),
            "p_definition_version_id": str(definition_version_id),
            "p_trigger_kind": trigger_kind,
            "p_trigger_ref": trigger_ref,
            "p_actor_user_id": str(actor_user_id) if actor_user_id else None,
            "p_idempotency_key_hash": idempotency_key_hash,
            "p_trigger_fingerprint": trigger_fingerprint,
            "p_trigger_context_digest": trigger_context_digest,
        }
        if sealed_input is not None:
            rpc = "create_workflow_run_with_context"
            payload["p_input_envelope"] = sealed_input
        return _scalar_uuid(await self._client.rpc(rpc, payload), function_name=rpc)

    async def load_context_record(
        self, *, organization_id: UUID, workflow_run_id: UUID, node_id: str | None
    ) -> dict[str, Any]:
        _require_uuid(organization_id, "organization_id")
        _require_uuid(workflow_run_id, "workflow_run_id")
        if node_id is not None and not _NODE_ID.fullmatch(node_id):
            raise ValueError("node_id is invalid")
        rpc = "read_workflow_context"
        value = await self._client.rpc(rpc, {
            "p_organization_id": str(organization_id),
            "p_workflow_run_id": str(workflow_run_id),
            "p_node_id": node_id,
        })
        if not isinstance(value, dict):
            raise WorkflowPersistenceError("WORKFLOW_CONTEXT_UNAVAILABLE")
        return value

    async def claim_step(
        self,
        *,
        organization_id: UUID,
        workflow_run_id: UUID,
        node_id: str,
        lease_token: UUID,
        lease_seconds: int = 60,
    ) -> WorkflowStepLease:
        _require_uuid(organization_id, "organization_id")
        _require_uuid(workflow_run_id, "workflow_run_id")
        _require_uuid(lease_token, "lease_token")
        if not isinstance(node_id, str) or not _NODE_ID.fullmatch(node_id):
            raise ValueError("node_id is invalid")
        if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, int) or not 5 <= lease_seconds <= 300:
            raise ValueError("lease_seconds must be between 5 and 300")
        result = await self._client.rpc(
            "claim_workflow_step",
            {
                "p_organization_id": str(organization_id),
                "p_workflow_run_id": str(workflow_run_id),
                "p_node_id": node_id,
                "p_lease_token": str(lease_token),
                "p_lease_seconds": lease_seconds,
            },
        )
        row = _one_row(result, function_name="claim_workflow_step")
        try:
            expires = datetime.fromisoformat(
                str(row["lease_expires_at"]).replace("Z", "+00:00")
            )
            generation = row["lease_generation"]
            attempt = row["attempt"]
            if isinstance(generation, bool) or not isinstance(generation, int):
                raise ValueError("invalid lease generation")
            if isinstance(attempt, bool) or not isinstance(attempt, int):
                raise ValueError("invalid lease attempt")
        except (KeyError, TypeError, ValueError) as exc:
            raise WorkflowPersistenceError(
                "claim_workflow_step returned malformed lease fields"
            ) from exc
        if expires.tzinfo is None or expires.utcoffset() is None:
            raise WorkflowPersistenceError("Workflow lease expiry must be timezone-aware")
        if generation < 1 or attempt < 1:
            raise WorkflowPersistenceError("Workflow lease counters must be positive")
        return WorkflowStepLease(generation, attempt, expires)

    async def complete_step(
        self,
        *,
        organization_id: UUID,
        workflow_run_id: UUID,
        node_id: str,
        lease_token: UUID,
        lease_generation: int,
        status: str,
        output_digest: str | None = None,
        output_ref: str | None = None,
        error_code: str | None = None,
        resume_at: datetime | None = None,
        sealed_output: str | None = None,
    ) -> str:
        _require_uuid(organization_id, "organization_id")
        _require_uuid(workflow_run_id, "workflow_run_id")
        _require_uuid(lease_token, "lease_token")
        if not isinstance(node_id, str) or not _NODE_ID.fullmatch(node_id):
            raise ValueError("node_id is invalid")
        if not isinstance(status, str) or status not in _STEP_STATES:
            raise ValueError("step status is invalid")
        if isinstance(lease_generation, bool) or not isinstance(lease_generation, int) or lease_generation < 1:
            raise ValueError("lease_generation must be positive")
        if output_digest is not None and (
            not isinstance(output_digest, str) or not _DIGEST.fullmatch(output_digest)
        ):
            raise ValueError("output_digest must be a SHA-256 digest")
        if output_ref is not None and (
            not isinstance(output_ref, str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,511}", output_ref)
        ):
            raise ValueError("output_ref must be a bounded opaque reference")
        if resume_at is not None and (
            not isinstance(resume_at, datetime)
            or resume_at.tzinfo is None
            or resume_at.utcoffset() is None
            or status != "waiting"
        ):
            raise ValueError("resume_at must be timezone-aware and only used for waiting steps")
        if status in _FAILURE_STATES:
            if not isinstance(error_code, str) or not _ERROR_CODE.fullmatch(error_code):
                raise ValueError("failure states require a bounded error_code")
        elif error_code is not None and (
            not isinstance(error_code, str) or not _ERROR_CODE.fullmatch(error_code)
        ):
            raise ValueError("error_code is invalid")
        rpc = "complete_workflow_step"
        payload = {
            "p_organization_id": str(organization_id),
            "p_workflow_run_id": str(workflow_run_id),
            "p_node_id": node_id,
            "p_lease_token": str(lease_token),
            "p_lease_generation": lease_generation,
            "p_status": status,
            "p_output_digest": output_digest,
            "p_output_ref": output_ref,
            "p_error_code": error_code,
            "p_resume_at": resume_at.isoformat() if resume_at is not None else None,
        }
        if sealed_output is not None:
            rpc = "complete_workflow_step_with_context"
            payload["p_output_envelope"] = sealed_output
        result = await self._client.rpc(rpc, payload)
        if isinstance(result, dict):
            result = result.get(rpc)
        if not isinstance(result, str) or result not in {
            "running", "waiting", "completed", "failed", "unknown_outcome", "quarantined"
        }:
            raise WorkflowPersistenceError("complete_workflow_step returned an invalid state")
        return str(result)

    async def release_due_waits(self, *, limit: int = 100) -> int:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            raise ValueError("limit must be between 1 and 500")
        result = await self._client.rpc(
            "release_due_workflow_waits", {"p_limit": limit}
        )
        if isinstance(result, dict):
            result = result.get("release_due_workflow_waits")
        if isinstance(result, bool) or not isinstance(result, int) or not 0 <= result <= limit:
            raise WorkflowPersistenceError("release_due_workflow_waits returned an invalid count")
        return result

    async def reconcile_expired_steps(
        self, *, limit: int = 100, max_attempts: int = 3
    ) -> WorkflowRecoveryReport:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            raise ValueError("limit must be between 1 and 500")
        if isinstance(max_attempts, bool) or not isinstance(max_attempts, int) or not 1 <= max_attempts <= 10:
            raise ValueError("max_attempts must be between 1 and 10")
        result = await self._client.rpc(
            "reconcile_expired_workflow_steps",
            {"p_limit": limit, "p_max_attempts": max_attempts},
        )
        row = _one_row(result, function_name="reconcile_expired_workflow_steps")
        values = {}
        for field in ("retried_steps", "failed_steps", "quarantined_runs"):
            value = row.get(field)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise WorkflowPersistenceError(
                    "reconcile_expired_workflow_steps returned invalid counters"
                )
            values[field] = value
        if values["quarantined_runs"] > limit:
            raise WorkflowPersistenceError(
                "reconcile_expired_workflow_steps exceeded run limit"
            )
        return WorkflowRecoveryReport(**values)

    async def cancel_run(
        self,
        *,
        organization_id: UUID,
        workflow_run_id: UUID,
        actor_user_id: UUID,
    ) -> bool:
        _require_uuid(organization_id, "organization_id")
        _require_uuid(workflow_run_id, "workflow_run_id")
        _require_uuid(actor_user_id, "actor_user_id")
        result = await self._client.rpc(
            "cancel_workflow_run",
            {
                "p_organization_id": str(organization_id),
                "p_workflow_run_id": str(workflow_run_id),
                "p_actor_user_id": str(actor_user_id),
            },
        )
        if isinstance(result, dict):
            result = result.get("cancel_workflow_run")
        if not isinstance(result, bool):
            raise WorkflowPersistenceError("cancel_workflow_run returned an invalid response")
        return result


__all__ = [
    "SupabaseWorkflowRepository",
    "WorkflowPersistenceError",
    "WorkflowRpcClient",
    "WorkflowStepLease",
    "WorkflowRecoveryReport",
]
