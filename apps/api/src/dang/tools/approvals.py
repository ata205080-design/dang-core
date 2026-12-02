from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"


@dataclass(frozen=True)
class ApprovalRecord:
    approval_id: UUID
    organization_id: UUID
    request_id: UUID
    requester_id: UUID
    approver_id: UUID | None
    payload_fingerprint: str
    tool_id: str
    tool_version: str
    approved: bool
    expires_at: datetime
    status: ApprovalStatus = ApprovalStatus.APPROVED


class ApprovalStore(Protocol):
    async def get_valid(self, approval_id: UUID) -> ApprovalRecord | None: ...


def validate_approval(
    approval: ApprovalRecord | None,
    *,
    organization_id: UUID,
    request_id: UUID,
    requester_id: UUID,
    payload_fingerprint: str,
    tool_id: str,
    tool_version: str,
) -> bool:
    if (
        approval is None
        or approval.status != ApprovalStatus.APPROVED
        or not approval.approved
        or approval.approver_id is None
    ):
        return False
    if approval.expires_at.tzinfo is None or approval.expires_at.utcoffset() is None:
        return False
    if approval.expires_at <= datetime.now(UTC):
        return False
    return all((
        approval.organization_id == organization_id,
        approval.request_id == request_id,
        approval.requester_id == requester_id,
        approval.approver_id != requester_id,
        approval.payload_fingerprint == payload_fingerprint,
        approval.tool_id == tool_id,
        approval.tool_version == tool_version,
    ))
