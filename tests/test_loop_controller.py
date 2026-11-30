from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from dang.core.harness import HarnessCounters, HarnessPolicy, HarnessSnapshot, HarnessState
from dang.core.loop_controller import (
    LoopDecision,
    LoopObservation,
    LoopUsageDelta,
    apply_loop_decision,
    evaluate_loop,
    record_trusted_usage,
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


def test_trusted_usage_is_counted_and_versioned():
    snapshot = make_snapshot()
    updated = record_trusted_usage(
        snapshot,
        LoopUsageDelta(
            completed_steps=1, tool_calls=2, model_calls=1,
            total_tokens=500, estimated_cost_microusd=120,
        ),
        expected_version=snapshot.version,
    )
    assert updated.version == snapshot.version + 1
    assert updated.counters.completed_steps == 1
    assert updated.counters.tool_calls == 2
    assert updated.counters.model_calls == 1
    assert updated.counters.total_tokens == 500
    assert updated.counters.estimated_cost_microusd == 120
    assert snapshot.counters.total_tokens == 0


def test_usage_metering_rejects_stale_version_and_non_running_state():
    snapshot = make_snapshot()
    with pytest.raises(ValueError, match="HARNESS_VERSION_CONFLICT"):
        record_trusted_usage(snapshot, LoopUsageDelta(tool_calls=1), expected_version=99)

    waiting = snapshot.model_copy(update={"state": HarnessState.PAUSED})
    with pytest.raises(ValueError, match="HARNESS_USAGE_STATE_NOT_RUNNING"):
        record_trusted_usage(waiting, LoopUsageDelta(tool_calls=1), expected_version=waiting.version)


def test_loop_budget_decision_pauses_harness():
    snapshot = make_snapshot(policy=HarnessPolicy(max_tool_calls=1), counters=HarnessCounters(tool_calls=1))
    evaluation = evaluate_loop(snapshot)
    updated = apply_loop_decision(snapshot, evaluation, expected_version=snapshot.version)
    assert updated.state == HarnessState.PAUSED
    assert updated.version == snapshot.version + 1


def test_repeated_action_decision_waits_for_user_review():
    snapshot = make_snapshot()
    evaluation = evaluate_loop(
        snapshot,
        LoopObservation(recent_action_fingerprints=("same", "same", "same")),
    )
    updated = apply_loop_decision(snapshot, evaluation, expected_version=snapshot.version)
    assert updated.state == HarnessState.WAITING_FOR_USER


def test_continue_decision_does_not_mutate_running_snapshot():
    snapshot = make_snapshot()
    evaluation = evaluate_loop(snapshot)
    updated = apply_loop_decision(snapshot, evaluation, expected_version=snapshot.version)
    assert updated is snapshot


def test_continue_decision_rejects_stale_harness_version():
    snapshot = make_snapshot()
    evaluation = evaluate_loop(snapshot)
    with pytest.raises(ValueError, match="HARNESS_VERSION_CONFLICT"):
        apply_loop_decision(snapshot, evaluation, expected_version=snapshot.version + 1)


def test_required_usage_metadata_pauses_when_provider_does_not_report_tokens():
    snapshot = make_snapshot(
        policy=HarnessPolicy(require_usage_metadata=True),
        counters=HarnessCounters(unmetered_model_calls=1),
    )
    result = evaluate_loop(snapshot)
    assert result.decision == LoopDecision.PAUSE_FOR_BUDGET
    assert result.reason_code == "LOOP_USAGE_METADATA_UNAVAILABLE"


def test_required_cost_metadata_pauses_when_provider_price_is_not_configured():
    snapshot = make_snapshot(
        policy=HarnessPolicy(require_cost_metadata=True),
        counters=HarnessCounters(unpriced_model_calls=1),
    )
    result = evaluate_loop(snapshot)
    assert result.decision == LoopDecision.PAUSE_FOR_BUDGET
    assert result.reason_code == "LOOP_COST_METADATA_UNAVAILABLE"
