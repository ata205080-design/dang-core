from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Literal, Mapping
from uuid import UUID


AuditOutcome = Literal["success", "denied", "failure"]

ALLOWED_EVENT_TYPES = frozenset(
    {
        "agent.run.completed",
        "agent.run.in_progress",
        "agent.run.failed",
        "agent.run.blocked",
        "agent.run.awaiting_approval",
        "prompt_security.blocked",
        "prompt_security.unavailable",
        "tool.dispatch.completed",
        "tool.dispatch.denied",
        "tool.dispatch.failed",
        "approval.requested",
        "approval.decided",
        "billing.subscription.changed",
        "billing.purchase.verified",
        "privacy.deletion.requested",
        "privacy.deletion.completed",
        "privacy.deletion.failed",
        "organization.permission.changed",
        "workflow.definition.created",
        "workflow.run.admitted",
        "workflow.run.replayed",
        "workflow.run.completed",
        "workflow.run.failed",
        "workflow.run.cancelled",
        "workflow.run.unknown_outcome",
        "workflow.run.quarantined",
        "workflow.step.started",
        "workflow.step.completed",
        "workflow.step.failed",
        "workflow.step.waiting",
        "workflow.step.unknown_outcome",
        "workflow.step.quarantined",
    }
)
ALLOWED_TARGET_TYPES = frozenset(
    {
        "agent_run", "tool", "approval", "subscription", "account", "user",
        "organization", "workflow", "workflow_run", "workflow_step",
    }
)
ALLOWED_DETAIL_KEYS = frozenset(
    {
        "request_id",
        "run_id",
        "tool_name",
        "approval_id",
        "error_code",
        "policy_code",
        "provider",
        "model",
        "latency_ms",
        "status",
        "resource_type",
        "resource_count",
        "idempotency_key_hash",
        "source",
        "reason_code",
        "previous_role",
        "new_role",
        "workflow_key",
        "definition_version",
        "trigger_kind",
        "node_id",
        "idempotency_key_hash",
    }
)
_SAFE_VALUE = re.compile(r"^[A-Za-z0-9._:/@+-]{1,160}$")


def _safe_details(details: Mapping[str, object] | None) -> dict[str, object]:
    if details is None:
        return {}
    if not isinstance(details, Mapping):
        raise ValueError("Audit details must be a mapping")
    if len(details) > len(ALLOWED_DETAIL_KEYS):
        raise ValueError("Audit details contain too many fields")

    sanitized: dict[str, object] = {}
    for key, value in details.items():
        if key not in ALLOWED_DETAIL_KEYS:
            raise ValueError(f"Audit detail key is not allowlisted: {key}")
        if isinstance(value, bool) or value is None:
            sanitized[key] = value
        elif isinstance(value, int):
            if abs(value) > 2**53 - 1:
                raise ValueError("Audit numeric detail is out of range")
            sanitized[key] = value
        elif isinstance(value, str) and _SAFE_VALUE.fullmatch(value):
            sanitized[key] = value
        else:
            raise ValueError(f"Audit detail value is not safe for key: {key}")

    encoded = json.dumps(sanitized, separators=(",", ":"), ensure_ascii=True)
    if len(encoded.encode("utf-8")) > 2048:
        raise ValueError("Audit details exceed the maximum size")
    return sanitized


@dataclass(frozen=True, slots=True)
class AuditEvent:
    organization_id: UUID
    actor_user_id: UUID | None
    event_type: str
    outcome: AuditOutcome
    target_type: str | None = None
    target_id: str | None = None
    trace_id: str | None = None
    details: Mapping[str, object] | None = None

    def to_record(self) -> dict[str, object]:
        if not isinstance(self.organization_id, UUID) or self.organization_id.int == 0:
            raise ValueError("Audit organization ID must be a valid UUID")
        if self.actor_user_id is not None and (
            not isinstance(self.actor_user_id, UUID) or self.actor_user_id.int == 0
        ):
            raise ValueError("Audit actor ID must be a valid UUID")
        if self.event_type not in ALLOWED_EVENT_TYPES:
            raise ValueError("Audit event type is not allowlisted")
        if self.outcome not in {"success", "denied", "failure"}:
            raise ValueError("Audit outcome is invalid")
        if self.target_type is not None and self.target_type not in ALLOWED_TARGET_TYPES:
            raise ValueError("Audit target type is not allowlisted")
        if self.target_id is not None and not _SAFE_VALUE.fullmatch(self.target_id):
            raise ValueError("Audit target ID is invalid")
        if self.trace_id is not None and not _SAFE_VALUE.fullmatch(self.trace_id):
            raise ValueError("Audit trace ID is invalid")

        return {
            "organization_id": str(self.organization_id),
            "actor_user_id": str(self.actor_user_id) if self.actor_user_id else None,
            "event_type": self.event_type,
            "target_type": self.target_type,
            "target_id": self.target_id,
            "outcome": self.outcome,
            "trace_id": self.trace_id,
            "details": _safe_details(self.details),
        }


__all__ = ["AuditEvent", "AuditOutcome", "ALLOWED_EVENT_TYPES"]
