from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from dang.core.harness import HarnessSnapshot


class LoopDecision(StrEnum):
    CONTINUE = "continue"
    PAUSE_FOR_BUDGET = "pause_for_budget"
    PAUSE_FOR_REVIEW = "pause_for_review"
    STOP_REPEATED_ACTION = "stop_repeated_action"


class LoopGuardConfig(BaseModel):
    """Runtime guardrails layered over the immutable limits in HarnessPolicy."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    max_identical_action_repeats: int = Field(default=3, ge=2, le=10)
    fingerprint_window: int = Field(default=12, ge=2, le=50)


class LoopObservation(BaseModel):
    """Bounded, non-sensitive observation supplied by the orchestration layer."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    recent_action_fingerprints: tuple[str, ...] = Field(default=(), max_length=50)


class LoopEvaluation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    decision: LoopDecision
    reason_code: str
    observed_at: datetime
    repeated_fingerprint: str | None = None
    repeat_count: int = Field(default=0, ge=0)


def evaluate_loop(
    snapshot: HarnessSnapshot,
    observation: LoopObservation | None = None,
    *,
    config: LoopGuardConfig | None = None,
    now: datetime | None = None,
) -> LoopEvaluation:
    """Evaluate run ceilings and repeated tool/action patterns without side effects.

    Call before scheduling each next planner/model/tool iteration. Usage counters
    must be updated by the trusted runtime, never by model-supplied values.
    """
    guard = config or LoopGuardConfig()
    observed_at = now or datetime.now(UTC)
    if observed_at.tzinfo is None or observed_at.utcoffset() is None:
        raise ValueError("Loop evaluation timestamp must be timezone-aware")
    if observed_at < snapshot.created_at:
        raise ValueError("Loop evaluation timestamp cannot precede run creation")

    policy = snapshot_policy(snapshot)
    counters = snapshot.counters
    elapsed = (observed_at - snapshot.created_at).total_seconds()

    limits = (
        (elapsed >= policy.max_wall_time_seconds, "LOOP_WALL_TIME_LIMIT"),
        (counters.completed_steps >= policy.max_steps, "LOOP_STEP_LIMIT"),
        (counters.tool_calls >= policy.max_tool_calls, "LOOP_TOOL_CALL_LIMIT"),
        (counters.model_calls >= policy.max_model_calls, "LOOP_MODEL_CALL_LIMIT"),
        (counters.total_tokens >= policy.max_total_tokens, "LOOP_TOKEN_LIMIT"),
        (
            counters.estimated_cost_microusd >= policy.max_estimated_cost_microusd,
            "LOOP_COST_LIMIT",
        ),
    )
    for exceeded, reason in limits:
        if exceeded:
            return LoopEvaluation(
                decision=LoopDecision.PAUSE_FOR_BUDGET,
                reason_code=reason,
                observed_at=observed_at,
            )

    fingerprints = observation.recent_action_fingerprints if observation else ()
    bounded = fingerprints[-guard.fingerprint_window :]
    if bounded:
        latest = bounded[-1]
        if not latest or len(latest) > 128:
            raise ValueError("Action fingerprints must be non-empty and <=128 chars")
        repeat_count = sum(1 for item in bounded if item == latest)
        if repeat_count >= guard.max_identical_action_repeats:
            return LoopEvaluation(
                decision=LoopDecision.STOP_REPEATED_ACTION,
                reason_code="LOOP_IDENTICAL_ACTION_REPEAT",
                observed_at=observed_at,
                repeated_fingerprint=latest,
                repeat_count=repeat_count,
            )

    return LoopEvaluation(
        decision=LoopDecision.CONTINUE,
        reason_code="LOOP_WITHIN_BUDGET",
        observed_at=observed_at,
    )


def snapshot_policy(snapshot: HarnessSnapshot):
    """Return the policy attached to the run, if present in its checkpoint.

    Harness v1 snapshots predate a dedicated policy field. Until the durable
    run contract adds one, policy is resolved from the reserved checkpoint key.
    """
    from dang.core.harness import HarnessPolicy

    raw = snapshot.checkpoint.get("_harness_policy")
    if raw is None:
        return HarnessPolicy()
    if not isinstance(raw, dict):
        raise ValueError("Reserved _harness_policy checkpoint value must be an object")
    return HarnessPolicy.model_validate(raw)
