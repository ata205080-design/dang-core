from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from dang.workflows.engine import WorkflowEngine


_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_EVENT_TYPE = re.compile(r"^[a-z][a-z0-9_.-]{0,47}$")
_EVENT_ID = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")


def _require_uuid(value: UUID, field_name: str) -> None:
    if not isinstance(value, UUID) or value.int == 0:
        raise ValueError(f"{field_name} must be a non-zero UUID")


@dataclass(frozen=True, slots=True)
class TrustedWorkflowPrincipal:
    """Identity resolved by authenticated server middleware, never request JSON."""

    organization_id: UUID
    actor_user_id: UUID

    def __post_init__(self) -> None:
        _require_uuid(self.organization_id, "organization_id")
        _require_uuid(self.actor_user_id, "actor_user_id")


@dataclass(frozen=True, slots=True)
class InternalWorkflowEvent:
    """Minimal trusted event envelope; raw event payloads are never persisted here."""

    organization_id: UUID
    event_type: str
    event_id: str
    payload_digest: str
    actor_user_id: UUID | None = None

    def __post_init__(self) -> None:
        _require_uuid(self.organization_id, "organization_id")
        if not isinstance(self.event_type, str) or not _EVENT_TYPE.fullmatch(
            self.event_type
        ):
            raise ValueError("event_type is invalid")
        if not isinstance(self.event_id, str) or not _EVENT_ID.fullmatch(self.event_id):
            raise ValueError("event_id is invalid")
        if not isinstance(self.payload_digest, str) or not _SHA256.fullmatch(
            self.payload_digest
        ):
            raise ValueError("payload_digest must be a lowercase SHA-256 digest")
        if self.actor_user_id is not None:
            _require_uuid(self.actor_user_id, "actor_user_id")


class WorkflowTriggerService:
    """Admits manual and trusted internal events; public and scheduled triggers are excluded."""

    def __init__(self, engine: WorkflowEngine) -> None:
        self._engine = engine

    async def admit_manual(
        self,
        *,
        principal: TrustedWorkflowPrincipal,
        workflow_registry_id: UUID,
        definition_version_id: UUID,
        request_id: UUID,
        idempotency_key: str,
        input_digest: str | None = None,
        input_data: dict[str, Any] | None = None,
    ) -> UUID:
        if not isinstance(principal, TrustedWorkflowPrincipal):
            raise ValueError("manual triggers require a trusted principal")
        _require_uuid(workflow_registry_id, "workflow_registry_id")
        _require_uuid(definition_version_id, "definition_version_id")
        _require_uuid(request_id, "request_id")
        if not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key) <= 512:
            raise ValueError("idempotency_key must contain 1 to 512 characters")
        if input_digest is not None and (
            not isinstance(input_digest, str) or not _SHA256.fullmatch(input_digest)
        ):
            raise ValueError("input_digest must be a lowercase SHA-256 digest")

        return await self._engine.start_run(
            organization_id=principal.organization_id,
            workflow_registry_id=workflow_registry_id,
            definition_version_id=definition_version_id,
            trigger_kind="manual",
            trigger_ref=f"manual:{request_id}",
            actor_user_id=principal.actor_user_id,
            idempotency_key=idempotency_key,
            trigger_context_digest=input_digest,
            **({"input_data": input_data} if input_data is not None else {}),
        )

    async def admit_internal_event(
        self,
        *,
        event: InternalWorkflowEvent,
        workflow_registry_id: UUID,
        definition_version_id: UUID,
        idempotency_key: str | None = None,
    ) -> UUID:
        if not isinstance(event, InternalWorkflowEvent):
            raise ValueError("event must be a trusted InternalWorkflowEvent")
        _require_uuid(workflow_registry_id, "workflow_registry_id")
        _require_uuid(definition_version_id, "definition_version_id")
        key = event.event_id if idempotency_key is None else idempotency_key
        if not isinstance(key, str) or not 1 <= len(key) <= 512:
            raise ValueError("idempotency_key must contain 1 to 512 characters")

        return await self._engine.start_run(
            organization_id=event.organization_id,
            workflow_registry_id=workflow_registry_id,
            definition_version_id=definition_version_id,
            trigger_kind="event",
            trigger_ref=f"event:{event.event_type}:{event.event_id}",
            actor_user_id=event.actor_user_id,
            idempotency_key=key,
            trigger_context_digest=event.payload_digest,
        )


__all__ = [
    "InternalWorkflowEvent",
    "TrustedWorkflowPrincipal",
    "WorkflowTriggerService",
]
