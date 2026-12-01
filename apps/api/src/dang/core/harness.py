from __future__ import annotations

import copy
import json
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class HarnessState(StrEnum):
    CREATED = "created"
    PLANNING = "planning"
    RUNNING = "running"
    WAITING_FOR_APPROVAL = "waiting_for_approval"
    WAITING_FOR_USER = "waiting_for_user"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    UNKNOWN_OUTCOME = "unknown_outcome"


TERMINAL_STATES = frozenset({
    HarnessState.COMPLETED,
    HarnessState.FAILED,
    HarnessState.REJECTED,
    HarnessState.CANCELLED,
    HarnessState.UNKNOWN_OUTCOME,
})

_ALLOWED_TRANSITIONS: dict[HarnessState, frozenset[HarnessState]] = {
    HarnessState.CREATED: frozenset({HarnessState.PLANNING, HarnessState.CANCELLED}),
    HarnessState.PLANNING: frozenset({
        HarnessState.RUNNING, HarnessState.WAITING_FOR_APPROVAL,
        HarnessState.FAILED, HarnessState.REJECTED, HarnessState.CANCELLED,
    }),
    HarnessState.RUNNING: frozenset({
        HarnessState.WAITING_FOR_APPROVAL, HarnessState.WAITING_FOR_USER,
        HarnessState.PAUSED, HarnessState.COMPLETED, HarnessState.FAILED,
        HarnessState.REJECTED, HarnessState.CANCELLED, HarnessState.UNKNOWN_OUTCOME,
    }),
    HarnessState.WAITING_FOR_APPROVAL: frozenset({
        HarnessState.RUNNING, HarnessState.REJECTED, HarnessState.CANCELLED,
        HarnessState.UNKNOWN_OUTCOME,
    }),
    HarnessState.WAITING_FOR_USER: frozenset({
        HarnessState.RUNNING, HarnessState.PLANNING,
        HarnessState.PAUSED, HarnessState.CANCELLED,
    }),
    HarnessState.PAUSED: frozenset({
        HarnessState.RUNNING, HarnessState.PLANNING, HarnessState.CANCELLED,
    }),
}


class HarnessPolicy(BaseModel):
    """Immutable per-run ceilings; enforcement is performed by the Loop Controller."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    max_wall_time_seconds: int = Field(default=300, ge=1, le=3600)
    max_steps: int = Field(default=12, ge=1, le=100)
    max_tool_calls: int = Field(default=20, ge=1, le=200)
    max_model_calls: int = Field(default=30, ge=1, le=300)
    max_total_tokens: int = Field(default=100_000, ge=1, le=2_000_000)
    max_estimated_cost_microusd: int = Field(default=5_000_000, ge=1, le=100_000_000)
    require_usage_metadata: bool = False
    require_cost_metadata: bool = False


class HarnessCounters(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    completed_steps: int = Field(default=0, ge=0)
    tool_calls: int = Field(default=0, ge=0)
    model_calls: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    estimated_cost_microusd: int = Field(default=0, ge=0)
    unmetered_model_calls: int = Field(default=0, ge=0)
    unpriced_model_calls: int = Field(default=0, ge=0)


class HarnessSnapshot(BaseModel):
    """Versioned, tenant-bound run state. Persistence is supplied by a later adapter."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: UUID
    organization_id: UUID
    actor_id: UUID
    request_id: UUID
    state: HarnessState = HarnessState.CREATED
    version: int = Field(default=0, ge=0)
    plan_id: UUID | None = None
    current_step_id: str | None = Field(default=None, min_length=1, max_length=32)
    checkpoint_version: int = Field(default=0, ge=0)
    checkpoint: dict[str, Any] = Field(default_factory=dict)
    counters: HarnessCounters = Field(default_factory=HarnessCounters)
    policy: HarnessPolicy = Field(default_factory=HarnessPolicy)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    last_error_code: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("updated_at")
    @classmethod
    def updated_at_not_before_created_at(cls, value: datetime, info) -> datetime:
        created_at = info.data.get("created_at")
        if created_at is not None and value < created_at:
            raise ValueError("Harness updated_at cannot precede created_at")
        return value

    @field_validator("created_at", "updated_at")
    @classmethod
    def require_timezone_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Harness timestamps must be timezone-aware")
        return value

    @field_validator("checkpoint")
    @classmethod
    def validate_checkpoint(cls, value: dict[str, Any]) -> dict[str, Any]:
        try:
            encoded = json.dumps(
                value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            ).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise ValueError("Harness checkpoint must contain finite JSON values") from exc
        if len(encoded) > 65_536:
            raise ValueError("Harness checkpoint exceeds the 64 KiB limit")
        return copy.deepcopy(value)


class HarnessTransitionError(ValueError):
    """Raised when a run transition is stale or not allowed."""


def transition_run(
    snapshot: HarnessSnapshot,
    target: HarnessState,
    *,
    expected_version: int,
    error_code: str | None = None,
) -> HarnessSnapshot:
    """Apply one optimistic, monotonic lifecycle transition without mutating input."""
    if snapshot.version != expected_version:
        raise HarnessTransitionError("HARNESS_VERSION_CONFLICT")
    if target not in _ALLOWED_TRANSITIONS.get(snapshot.state, frozenset()):
        raise HarnessTransitionError("HARNESS_TRANSITION_NOT_ALLOWED")
    if target in {HarnessState.FAILED, HarnessState.REJECTED, HarnessState.UNKNOWN_OUTCOME}:
        if not error_code:
            raise HarnessTransitionError("HARNESS_TERMINAL_ERROR_CODE_REQUIRED")
    elif error_code is not None:
        raise HarnessTransitionError("HARNESS_UNEXPECTED_ERROR_CODE")

    return HarnessSnapshot.model_validate({
        **snapshot.model_dump(),
        "state": target,
        "version": snapshot.version + 1,
        "updated_at": datetime.now(UTC),
        "last_error_code": error_code,
    })


def save_checkpoint(
    snapshot: HarnessSnapshot,
    checkpoint: dict[str, Any],
    *,
    expected_version: int,
    current_step_id: str | None,
    plan_id: UUID | None = None,
) -> HarnessSnapshot:
    """Create a new immutable checkpoint revision using optimistic concurrency."""
    if snapshot.version != expected_version:
        raise HarnessTransitionError("HARNESS_VERSION_CONFLICT")
    if snapshot.state not in {
        HarnessState.PLANNING, HarnessState.RUNNING,
        HarnessState.WAITING_FOR_APPROVAL, HarnessState.WAITING_FOR_USER,
        HarnessState.PAUSED,
    }:
        raise HarnessTransitionError("HARNESS_CHECKPOINT_STATE_NOT_ALLOWED")
    if current_step_id is not None and not current_step_id.strip():
        raise HarnessTransitionError("HARNESS_STEP_ID_INVALID")

    return HarnessSnapshot.model_validate({
        **snapshot.model_dump(),
        "version": snapshot.version + 1,
        "checkpoint_version": snapshot.checkpoint_version + 1,
        "checkpoint": checkpoint,
        "current_step_id": current_step_id,
        "plan_id": plan_id if plan_id is not None else snapshot.plan_id,
        "updated_at": datetime.now(UTC),
    })


class HarnessUserDecision(StrEnum):
    CONTINUE = "continue"
    STOP = "stop"
    REPLAN = "replan"


def resume_run(
    snapshot: HarnessSnapshot,
    *,
    decision: HarnessUserDecision,
    expected_version: int,
    organization_id: UUID,
    actor_id: UUID,
    actor_role: str,
) -> HarnessSnapshot:
    """Apply an authenticated user decision to a paused run with tenant/version fencing.

    Callers must supply organization, actor, and role from verified server-side
    identity context, never from the request body.
    """
    if organization_id != snapshot.organization_id:
        raise HarnessTransitionError("HARNESS_TENANT_SCOPE_MISMATCH")
    privileged = actor_role.strip().lower() in {"owner", "admin", "manager"}
    if actor_id != snapshot.actor_id and (
        not privileged or decision != HarnessUserDecision.STOP
    ):
        # A manager may cancel another member's run, but may not continue or
        # replan it under a different actor identity. Delegated execution needs
        # its own explicit, audited authorization contract.
        raise HarnessTransitionError("HARNESS_ACTOR_NOT_AUTHORIZED")
    if snapshot.version != expected_version:
        raise HarnessTransitionError("HARNESS_VERSION_CONFLICT")
    if snapshot.state == HarnessState.WAITING_FOR_APPROVAL:
        raise HarnessTransitionError("HARNESS_APPROVAL_MUST_USE_APPROVAL_GATE")
    if snapshot.state not in {HarnessState.PAUSED, HarnessState.WAITING_FOR_USER}:
        raise HarnessTransitionError("HARNESS_RUN_NOT_RESUMABLE")

    if decision == HarnessUserDecision.STOP:
        target = HarnessState.CANCELLED
    elif decision == HarnessUserDecision.CONTINUE:
        target = HarnessState.RUNNING
    elif decision == HarnessUserDecision.REPLAN:
        target = HarnessState.PLANNING
    else:
        raise HarnessTransitionError("HARNESS_USER_DECISION_UNSUPPORTED")

    return transition_run(
        snapshot,
        target,
        expected_version=expected_version,
    )
