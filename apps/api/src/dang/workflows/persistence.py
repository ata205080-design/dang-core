from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol
from uuid import UUID

from dang.workflows.definitions import WorkflowDefinition


WorkflowTrigger = Literal["manual", "event"]
WorkflowStepStatus = Literal[
    "completed", "failed", "waiting", "unknown_outcome", "quarantined"
]


class WorkflowPersistenceError(RuntimeError):
    """Raised when the trusted workflow persistence boundary fails."""


@dataclass(frozen=True, slots=True)
class WorkflowStepLease:
    lease_generation: int
    attempt: int
    lease_expires_at: datetime


class WorkflowRepository(Protocol):
    """Persistence contract used by the workflow coordinator."""

    async def create_definition_version(
        self,
        *,
        organization_id: UUID,
        workflow_registry_id: UUID,
        actor_user_id: UUID,
        definition: WorkflowDefinition,
    ) -> UUID: ...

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
    ) -> UUID: ...

    async def claim_step(
        self,
        *,
        organization_id: UUID,
        workflow_run_id: UUID,
        node_id: str,
        lease_token: UUID,
        lease_seconds: int = 60,
    ) -> WorkflowStepLease: ...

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
    ) -> str: ...

    async def cancel_run(
        self,
        *,
        organization_id: UUID,
        workflow_run_id: UUID,
        actor_user_id: UUID,
    ) -> bool: ...


__all__ = [
    "WorkflowPersistenceError",
    "WorkflowRepository",
    "WorkflowStepLease",
    "WorkflowStepStatus",
    "WorkflowTrigger",
]
