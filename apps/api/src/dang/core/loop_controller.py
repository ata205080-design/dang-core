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

    policy = snapshot.policy
    counters = snapshot.counters
    elapsed = (observed_at - snapshot.created_at).total_seconds()

    if policy.require_usage_metadata and counters.unmetered_model_calls > 0:
        return LoopEvaluation(
            decision=LoopDecision.PAUSE_FOR_BUDGET,
            reason_code="LOOP_USAGE_METADATA_UNAVAILABLE",
            observed_at=observed_at,
        )
    if policy.require_cost_metadata and counters.unpriced_model_calls > 0:
        return LoopEvaluation(
            decision=LoopDecision.PAUSE_FOR_BUDGET,
            reason_code="LOOP_COST_METADATA_UNAVAILABLE",
            observed_at=observed_at,
        )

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
        if any(not item or len(item) > 128 for item in bounded):
            raise ValueError("Action fingerprints must be non-empty and <=128 chars")
        latest = bounded[-1]
        repeat_count = 0
        for item in reversed(bounded):
            if item != latest:
                break
            repeat_count += 1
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



class LoopUsageDelta(BaseModel):
    """Trusted metering delta from provider/tool adapters; never model-authored."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    completed_steps: int = Field(default=0, ge=0, le=100)
    tool_calls: int = Field(default=0, ge=0, le=200)
    model_calls: int = Field(default=0, ge=0, le=300)
    total_tokens: int = Field(default=0, ge=0, le=2_000_000)
    estimated_cost_microusd: int = Field(default=0, ge=0, le=100_000_000)
    unmetered_model_calls: int = Field(default=0, ge=0, le=300)
    unpriced_model_calls: int = Field(default=0, ge=0, le=300)


def record_trusted_usage(
    snapshot: HarnessSnapshot,
    delta: LoopUsageDelta,
    *,
    expected_version: int,
) -> HarnessSnapshot:
    """Apply trusted adapter metering with optimistic concurrency while RUNNING."""
    from dang.core.harness import HarnessCounters, HarnessState, HarnessTransitionError

    if snapshot.version != expected_version:
        raise HarnessTransitionError("HARNESS_VERSION_CONFLICT")
    if snapshot.state != HarnessState.RUNNING:
        raise HarnessTransitionError("HARNESS_USAGE_STATE_NOT_RUNNING")
    current = snapshot.counters
    updated = HarnessCounters(
        completed_steps=current.completed_steps + delta.completed_steps,
        tool_calls=current.tool_calls + delta.tool_calls,
        model_calls=current.model_calls + delta.model_calls,
        total_tokens=current.total_tokens + delta.total_tokens,
        estimated_cost_microusd=current.estimated_cost_microusd
        + delta.estimated_cost_microusd,
        unmetered_model_calls=(
            current.unmetered_model_calls + delta.unmetered_model_calls
        ),
        unpriced_model_calls=current.unpriced_model_calls + delta.unpriced_model_calls,
    )
    return HarnessSnapshot.model_validate(
        {
            **snapshot.model_dump(),
            "counters": updated.model_dump(),
            "version": snapshot.version + 1,
            "updated_at": datetime.now(UTC),
        }
    )


def apply_loop_decision(
    snapshot: HarnessSnapshot,
    evaluation: LoopEvaluation,
    *,
    expected_version: int,
) -> HarnessSnapshot:
    """Translate a loop decision into a safe Harness lifecycle transition."""
    from dang.core.harness import HarnessState, HarnessTransitionError, transition_run

    if snapshot.version != expected_version:
        raise HarnessTransitionError("HARNESS_VERSION_CONFLICT")
    if evaluation.decision == LoopDecision.CONTINUE:
        if snapshot.state != HarnessState.RUNNING:
            raise ValueError("LOOP_CONTINUE_REQUIRES_RUNNING_STATE")
        return snapshot
    if evaluation.decision == LoopDecision.PAUSE_FOR_BUDGET:
        target = HarnessState.PAUSED
        error_code = None
    elif evaluation.decision in {
        LoopDecision.PAUSE_FOR_REVIEW,
        LoopDecision.STOP_REPEATED_ACTION,
    }:
        target = HarnessState.WAITING_FOR_USER
        error_code = None
    else:
        raise ValueError("LOOP_DECISION_UNSUPPORTED")

    return transition_run(
        snapshot,
        target,
        expected_version=expected_version,
        error_code=error_code,
    )
