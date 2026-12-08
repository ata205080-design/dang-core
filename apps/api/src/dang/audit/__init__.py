"""Durable, tenant-scoped audit event contracts and persistence."""

from dang.audit.events import AuditEvent, AuditOutcome
from dang.audit.logger import AuditEventWriter

__all__ = ["AuditEvent", "AuditEventOutcome", "AuditEventWriter"]
AuditEventOutcome = AuditOutcome
