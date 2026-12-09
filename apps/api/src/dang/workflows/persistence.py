from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID


class WorkflowRpcClient(Protocol):
    async def rpc(self, function_name: str, payload: dict[str, Any]) -> Any: ...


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
        return UUID(str(value))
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
    ) -> UUID:
        result = await self._client.rpc(
            "create_workflow_run",
            {
                "p_organization_id": str(organization_id),
                "p_workflow_registry_id": str(workflow_registry_id),
                "p_definition_version_id": str(definition_version_id),
                "p_trigger_kind": trigger_kind,
                "p_trigger_ref": trigger_ref,
                "p_actor_user_id": str(actor_user_id) if actor_user_id else None,
                "p_idempotency_key_hash": idempotency_key_hash,
                "p_trigger_fingerprint": trigger_fingerprint,
            },
        )
        return _scalar_uuid(result, function_name="create_workflow_run")

    async def claim_step(
        self,
        *,
        organization_id: UUID,
        workflow_run_id: UUID,
        node_id: str,
        lease_token: UUID,
        lease_seconds: int = 60,
    ) -> WorkflowStepLease:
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
            generation = int(row["lease_generation"])
            attempt = int(row["attempt"])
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
        error_code: str | None = None,
    ) -> str:
        result = await self._client.rpc(
            "complete_workflow_step",
            {
                "p_organization_id": str(organization_id),
                "p_workflow_run_id": str(workflow_run_id),
                "p_node_id": node_id,
                "p_lease_token": str(lease_token),
                "p_lease_generation": lease_generation,
                "p_status": status,
                "p_output_digest": output_digest,
                "p_error_code": error_code,
            },
        )
        if isinstance(result, dict):
            result = result.get("complete_workflow_step")
        if result not in {
            "running", "waiting", "completed", "failed", "unknown_outcome", "quarantined"
        }:
            raise WorkflowPersistenceError("complete_workflow_step returned an invalid state")
        return str(result)

    async def cancel_run(
        self,
        *,
        organization_id: UUID,
        workflow_run_id: UUID,
        actor_user_id: UUID,
    ) -> bool:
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
]
