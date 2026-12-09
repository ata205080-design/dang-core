from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

import httpx

from dang.integrations.supabase_rest import SupabaseRestClient
from dang.workflows.definitions import WorkflowDefinition


WorkflowTrigger = Literal["manual", "event"]
WorkflowStepStatus = Literal[
    "completed", "failed", "waiting", "unknown_outcome", "quarantined"
]

_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_SAFE_TRIGGER_REF = re.compile(r"^[A-Za-z0-9._:/@+-]{1,160}$")
_ERROR_CODE = re.compile(r"^[A-Z0-9_]{1,96}$")
_STEP_STATUSES = frozenset(
    {"completed", "failed", "waiting", "unknown_outcome", "quarantined"}
)
_FAILURE_STATUSES = frozenset({"failed", "unknown_outcome", "quarantined"})


class WorkflowPersistenceError(RuntimeError):
    """Raised when the trusted workflow persistence boundary fails."""


@dataclass(frozen=True, slots=True)
class WorkflowStepLease:
    lease_generation: int
    attempt: int
    lease_expires_at: datetime


class SupabaseWorkflowRepository:
    """Trusted service-role adapter for the workflow persistence RPC boundary.

    The repository intentionally has no user-token parameter. Tenant/actor IDs
    must come from verified server-side identity context before this boundary.
    """

    def __init__(self, client: SupabaseRestClient) -> None:
        self._client = client

    @staticmethod
    def _require_uuid(value: UUID, field_name: str) -> None:
        if not isinstance(value, UUID) or value.int == 0:
            raise ValueError(f"{field_name} must be a non-zero UUID")

    async def _rpc(self, function_name: str, payload: dict[str, Any]) -> Any:
        try:
            return await self._client.rpc(function_name, payload)
        except httpx.HTTPError as exc:
            raise WorkflowPersistenceError(
                f"Workflow persistence RPC failed: {function_name}"
            ) from exc

    @staticmethod
    def _uuid_result(value: Any, operation: str) -> UUID:
        try:
            parsed = UUID(str(value))
        except (TypeError, ValueError, AttributeError) as exc:
            raise WorkflowPersistenceError(
                f"Workflow persistence returned an invalid ID: {operation}"
            ) from exc
        if parsed.int == 0:
            raise WorkflowPersistenceError(
                f"Workflow persistence returned an empty ID: {operation}"
            )
        return parsed

    async def create_definition_version(
        self,
        *,
        organization_id: UUID,
        workflow_registry_id: UUID,
        actor_user_id: UUID,
        definition: WorkflowDefinition,
    ) -> UUID:
        self._require_uuid(organization_id, "organization_id")
        self._require_uuid(workflow_registry_id, "workflow_registry_id")
        self._require_uuid(actor_user_id, "actor_user_id")
        if not isinstance(definition, WorkflowDefinition):
            raise TypeError("definition must be a validated WorkflowDefinition")

        result = await self._rpc(
            "create_workflow_definition_version",
            {
                "p_organization_id": str(organization_id),
                "p_workflow_registry_id": str(workflow_registry_id),
                "p_version": definition.version,
                "p_definition": definition.model_dump(mode="json"),
                "p_definition_digest": definition.definition_digest(),
                "p_actor_user_id": str(actor_user_id),
            },
        )
        return self._uuid_result(result, "create_workflow_definition_version")

    async def create_run(
        self,
        *,
        organization_id: UUID,
        workflow_registry_id: UUID,
        definition_version_id: UUID,
        trigger_kind: WorkflowTrigger,
        trigger_ref: str | None,
        actor_user_id: UUID | None,
        idempotency_key_hash: str,
        trigger_fingerprint: str,
    ) -> UUID:
        self._require_uuid(organization_id, "organization_id")
        self._require_uuid(workflow_registry_id, "workflow_registry_id")
        self._require_uuid(definition_version_id, "definition_version_id")
        if trigger_kind not in {"manual", "event"}:
            raise ValueError("trigger_kind must be manual or event")
        if trigger_kind == "manual" and actor_user_id is None:
            raise ValueError("Manual workflow runs require a verified actor")
        if actor_user_id is not None:
            self._require_uuid(actor_user_id, "actor_user_id")
        if trigger_ref is not None and not _SAFE_TRIGGER_REF.fullmatch(trigger_ref):
            raise ValueError("trigger_ref is invalid")
        if not _DIGEST.fullmatch(idempotency_key_hash):
            raise ValueError("idempotency_key_hash must be a lowercase SHA-256 digest")
        if not _DIGEST.fullmatch(trigger_fingerprint):
            raise ValueError("trigger_fingerprint must be a lowercase SHA-256 digest")

        result = await self._rpc(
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
        return self._uuid_result(result, "create_workflow_run")

    async def claim_step(
        self,
        *,
        organization_id: UUID,
        workflow_run_id: UUID,
        node_id: str,
        lease_token: UUID,
        lease_seconds: int = 60,
    ) -> WorkflowStepLease:
        self._require_uuid(organization_id, "organization_id")
        self._require_uuid(workflow_run_id, "workflow_run_id")
        self._require_uuid(lease_token, "lease_token")
        if not isinstance(node_id, str) or not re.fullmatch(
            r"[A-Za-z][A-Za-z0-9_-]{0,47}", node_id
        ):
            raise ValueError("node_id is invalid")
        if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, int):
            raise ValueError("lease_seconds must be an integer")
        if not 5 <= lease_seconds <= 300:
            raise ValueError("lease_seconds must be between 5 and 300")

        result = await self._rpc(
            "claim_workflow_step",
            {
                "p_organization_id": str(organization_id),
                "p_workflow_run_id": str(workflow_run_id),
                "p_node_id": node_id,
                "p_lease_token": str(lease_token),
                "p_lease_seconds": lease_seconds,
            },
        )
        if isinstance(result, list):
            if len(result) != 1:
                raise WorkflowPersistenceError(
                    "Workflow claim RPC must return exactly one lease row"
                )
            row = result[0]
        else:
            row = result
        if not isinstance(row, dict):
            raise WorkflowPersistenceError("Workflow claim RPC returned an invalid row")
        try:
            generation = row["lease_generation"]
            attempt = row["attempt"]
            expiry = datetime.fromisoformat(
                str(row["lease_expires_at"]).replace("Z", "+00:00")
            )
            if (
                isinstance(generation, bool) or not isinstance(generation, int)
                or generation < 1
                or isinstance(attempt, bool) or not isinstance(attempt, int)
                or attempt < 1
                or expiry.tzinfo is None or expiry.utcoffset() is None
            ):
                raise ValueError("invalid lease fields")
        except (KeyError, TypeError, ValueError) as exc:
            raise WorkflowPersistenceError(
                "Workflow claim RPC returned invalid lease metadata"
            ) from exc
        return WorkflowStepLease(
            lease_generation=generation,
            attempt=attempt,
            lease_expires_at=expiry,
        )

    async def complete_step(
        self,
        *,
        organization_id: UUID,
        workflow_run_id: UUID,
        node_id: str,
        lease_token: UUID,
        lease_generation: int,
        status: WorkflowStepStatus,
        output_digest: str | None = None,
        error_code: str | None = None,
    ) -> str:
        self._require_uuid(organization_id, "organization_id")
        self._require_uuid(workflow_run_id, "workflow_run_id")
        self._require_uuid(lease_token, "lease_token")
        if not isinstance(node_id, str) or not re.fullmatch(
            r"[A-Za-z][A-Za-z0-9_-]{0,47}", node_id
        ):
            raise ValueError("node_id is invalid")
        if status not in _STEP_STATUSES:
            raise ValueError("status is not supported")
        if isinstance(lease_generation, bool) or not isinstance(lease_generation, int):
            raise ValueError("lease_generation must be an integer")
        if lease_generation < 1:
            raise ValueError("lease_generation must be positive")
        if output_digest is not None and not _DIGEST.fullmatch(output_digest):
            raise ValueError("output_digest must be a lowercase SHA-256 digest")
        if status in _FAILURE_STATUSES:
            if error_code is None or not _ERROR_CODE.fullmatch(error_code):
                raise ValueError("Failure statuses require a bounded error_code")
        elif error_code is not None and not _ERROR_CODE.fullmatch(error_code):
            raise ValueError("error_code is invalid")

        result = await self._rpc(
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
        if not isinstance(result, str) or result not in {
            "running", "waiting", "completed", "failed", "unknown_outcome", "quarantined"
        }:
            raise WorkflowPersistenceError("Workflow completion RPC returned an invalid status")
        return result

    async def cancel_run(
        self,
        *,
        organization_id: UUID,
        workflow_run_id: UUID,
        actor_user_id: UUID,
    ) -> bool:
        self._require_uuid(organization_id, "organization_id")
        self._require_uuid(workflow_run_id, "workflow_run_id")
        self._require_uuid(actor_user_id, "actor_user_id")
        result = await self._rpc(
            "cancel_workflow_run",
            {
                "p_organization_id": str(organization_id),
                "p_workflow_run_id": str(workflow_run_id),
                "p_actor_user_id": str(actor_user_id),
            },
        )
        if not isinstance(result, bool):
            raise WorkflowPersistenceError("Workflow cancellation RPC returned an invalid result")
        return result


__all__ = [
    "SupabaseWorkflowRepository",
    "WorkflowPersistenceError",
    "WorkflowStepLease",
]
