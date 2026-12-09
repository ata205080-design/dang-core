from __future__ import annotations

import logging
from typing import Protocol

from dang.audit.events import AuditEvent

logger = logging.getLogger(__name__)


class AuditEventRepository(Protocol):
    async def insert_audit_event(self, record: dict[str, object]) -> None: ...


class AuditEventWriter:
    """Persist bounded audit events without ever storing raw prompts or secrets.

    Best-effort writes are reserved for operational outcomes. Callers must use
    required=True for security/accountability events whose associated action
    must not continue when durable evidence cannot be written.
    """

    def __init__(self, repository: AuditEventRepository) -> None:
        self._repository = repository

    async def record(self, event: AuditEvent, *, required: bool = False) -> bool:
        try:
            record = event.to_record()
            await self._repository.insert_audit_event(record)
        except Exception:
            if required:
                raise
            logger.warning(
                "Best-effort audit persistence failed",
                extra={"audit_event_type": event.event_type},
            )
            return False
        return True


__all__ = ["AuditEventRepository", "AuditEventWriter"]
