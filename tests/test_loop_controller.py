from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from dang.core.harness import HarnessCounters, HarnessPolicy, HarnessSnapshot, HarnessState
from dang.core.loop_controller import (
    LoopDecision,
    LoopObservation,
    evaluate_loop,
)


def make_snapshot(*, policy=None, counters=None, created_at=None):
    return HarnessSnapshot(
        run_id=uuid4(),
        organization_id=uuid4(),
        actor_id=uuid4(),
        request_id=uuid4(),
        state=HarnessState.RUNNING,
        policy=policy or HarnessPolicy(),
        counters=counters or HarnessCounters(),
        created_at=created_at or datetime.now(UTC) - timedelta(seconds=1),
    )


def test_loop_continues_when_within_all_limits():
    snapshot = make_snapshot()
    result = evaluate_loop(snapshot, now=datetime.now(UTC))
    assert result.decision == LoopDecision.CONTINUE
    assert result.reason_code == "LOOP_WITHIN_BUDGET"


@pytest.mark.parametrize(
    ("policy", "counters", "reason"),
    [
        (HarnessPolicy(max_steps=2), HarnessCounters(completed_steps=2), "LOOP_STEP_LIMIT"),
        (HarnessPolicy(max_tool_calls=2), HarnessCounters(tool_calls=2), "LOOP_TOOL_CALL_LIMIT"),
        (HarnessPolicy(max_model_calls=2), HarnessCounters(model_calls=2), "LOOP_MODEL_CALL_LIMIT"),
        (HarnessPolicy(max_total_tokens=100), HarnessCounters(total_tokens=100), "LOOP_TOKEN_LIMIT"),
        (
            HarnessPolicy(max_estimated_cost_microusd=100),
            HarnessCounters(estimated_cost_microusd=100),
            "LOOP_COST_LIMIT",
        ),
    ],
)
def test_loop_pauses_at_each_usage_ceiling(policy, counters, reason):
    result = evaluate_loop(make_snapshot(policy=policy, counters=counters))
    assert result.decision == LoopDecision.PAUSE_FOR_BUDGET
    assert result.reason_code == reason


def test_loop_pauses_at_wall_time_limit():
    created = datetime.now(UTC) - timedelta(seconds=10)
    snapshot = make_snapshot(
        policy=HarnessPolicy(max_wall_time_seconds=5),
        created_at=created,
    )
    result = evaluate_loop(snapshot, now=created + timedelta(seconds=5))
    assert result.decision == LoopDecision.PAUSE_FOR_BUDGET
    assert result.reason_code == "LOOP_WALL_TIME_LIMIT"


def test_repeated_action_is_stopped_before_another_iteration():
    snapshot = make_snapshot()
    result = evaluate_loop(
        snapshot,
        LoopObservation(recent_action_fingerprints=("read-stock", "read-stock", "read-stock")),
    )
    assert result.decision == LoopDecision.STOP_REPEATED_ACTION
    assert result.reason_code == "LOOP_IDENTICAL_ACTION_REPEAT"
    assert result.repeated_fingerprint == "read-stock"
    assert result.repeat_count == 3


def test_nonconsecutive_action_repeats_are_not_mistaken_for_a_stuck_loop():
    snapshot = make_snapshot()
    result = evaluate_loop(
        snapshot,
        LoopObservation(recent_action_fingerprints=("read-stock", "write-order", "read-stock")),
    )
    assert result.decision == LoopDecision.CONTINUE


def test_spaced_repeated_actions_do_not_trigger_consecutive_loop_guard():
    snapshot = make_snapshot()
    result = evaluate_loop(
        snapshot,
        LoopObservation(
            recent_action_fingerprints=(
                "read-stock", "write-order", "read-stock", "send-message", "read-stock"
            )
        ),
    )
    assert result.decision == LoopDecision.CONTINUE


def test_loop_controller_does_not_mutate_harness_snapshot():
    snapshot = make_snapshot()
    before = snapshot.model_dump()
    evaluate_loop(snapshot, LoopObservation(recent_action_fingerprints=("a", "a", "a")))
    assert snapshot.model_dump() == before


def test_loop_rejects_naive_or_pre_creation_clock():
    snapshot = make_snapshot()
    with pytest.raises(ValueError, match="timezone-aware"):
        evaluate_loop(snapshot, now=datetime.now())
    with pytest.raises(ValueError, match="precede run creation"):
        evaluate_loop(snapshot, now=snapshot.created_at - timedelta(seconds=1))
