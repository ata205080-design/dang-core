from __future__ import annotations

from uuid import uuid4

import pytest
from pydantic import ValidationError

from dang.core.harness import (
    HarnessSnapshot,
    HarnessState,
    HarnessTransitionError,
    HarnessUserDecision,
    resume_run,
    save_checkpoint,
    transition_run,
)


def make_snapshot(*, state=HarnessState.CREATED, version=0, checkpoint=None):
    return HarnessSnapshot(
        run_id=uuid4(),
        organization_id=uuid4(),
        actor_id=uuid4(),
        request_id=uuid4(),
        state=state,
        version=version,
        checkpoint={} if checkpoint is None else checkpoint,
    )


def test_lifecycle_transition_is_optimistic_and_returns_new_snapshot():
    original = make_snapshot()
    planning = transition_run(
        original, HarnessState.PLANNING, expected_version=0
    )
    running = transition_run(
        planning, HarnessState.RUNNING, expected_version=1
    )

    assert original.state == HarnessState.CREATED
    assert original.version == 0
    assert running.state == HarnessState.RUNNING
    assert running.version == 2


def test_stale_transition_is_rejected():
    snapshot = make_snapshot(state=HarnessState.RUNNING, version=4)

    with pytest.raises(HarnessTransitionError, match="HARNESS_VERSION_CONFLICT"):
        transition_run(snapshot, HarnessState.PAUSED, expected_version=3)


def test_terminal_state_cannot_be_resumed():
    snapshot = make_snapshot(state=HarnessState.COMPLETED, version=2)

    with pytest.raises(HarnessTransitionError, match="HARNESS_TRANSITION_NOT_ALLOWED"):
        transition_run(snapshot, HarnessState.RUNNING, expected_version=2)


def test_unknown_outcome_requires_error_code_and_is_terminal():
    snapshot = make_snapshot(state=HarnessState.RUNNING)

    with pytest.raises(
        HarnessTransitionError, match="HARNESS_TERMINAL_ERROR_CODE_REQUIRED"
    ):
        transition_run(snapshot, HarnessState.UNKNOWN_OUTCOME, expected_version=0)

    quarantined = transition_run(
        snapshot,
        HarnessState.UNKNOWN_OUTCOME,
        expected_version=0,
        error_code="PROVIDER_RESULT_UNCONFIRMED",
    )
    assert quarantined.last_error_code == "PROVIDER_RESULT_UNCONFIRMED"


def test_checkpoint_revision_is_bounded_versioned_and_detached():
    original_data = {"step_results": [{"step_id": "step_1", "status": "succeeded"}]}
    snapshot = make_snapshot(state=HarnessState.RUNNING, checkpoint=original_data)
    original_data["step_results"][0]["status"] = "mutated"

    assert snapshot.checkpoint["step_results"][0]["status"] == "succeeded"

    updated = save_checkpoint(
        snapshot,
        {"step_results": [{"step_id": "step_1", "status": "succeeded"}]},
        expected_version=0,
        current_step_id="step_2",
        plan_id=uuid4(),
    )

    assert updated.version == 1
    assert updated.checkpoint_version == 1
    assert updated.current_step_id == "step_2"
    assert snapshot.version == 0


def test_checkpoint_rejects_stale_versions_and_invalid_states():
    snapshot = make_snapshot(state=HarnessState.RUNNING, version=3)

    with pytest.raises(HarnessTransitionError, match="HARNESS_VERSION_CONFLICT"):
        save_checkpoint(
            snapshot, {}, expected_version=2, current_step_id=None
        )

    created = make_snapshot()
    with pytest.raises(
        HarnessTransitionError, match="HARNESS_CHECKPOINT_STATE_NOT_ALLOWED"
    ):
        save_checkpoint(created, {}, expected_version=0, current_step_id=None)


def test_checkpoint_rejects_non_json_and_oversized_payloads():
    snapshot = make_snapshot(state=HarnessState.RUNNING)

    with pytest.raises(ValidationError, match="finite JSON"):
        save_checkpoint(
            snapshot, {"unsafe": float("nan")}, expected_version=0,
            current_step_id="step_1",
        )

    with pytest.raises(ValidationError, match="64 KiB"):
        save_checkpoint(
            snapshot, {"payload": "x" * 66_000}, expected_version=0,
            current_step_id="step_1",
        )


def test_waiting_for_user_can_resume_or_pause_but_not_complete_directly():
    waiting = make_snapshot(state=HarnessState.WAITING_FOR_USER, version=5)

    resumed = transition_run(waiting, HarnessState.RUNNING, expected_version=5)
    assert resumed.state == HarnessState.RUNNING

    with pytest.raises(HarnessTransitionError, match="HARNESS_TRANSITION_NOT_ALLOWED"):
        transition_run(waiting, HarnessState.COMPLETED, expected_version=5)


def test_authenticated_actor_can_continue_paused_run_with_current_version():
    snapshot = make_snapshot(state=HarnessState.PAUSED, version=4)
    resumed = resume_run(
        snapshot,
        decision=HarnessUserDecision.CONTINUE,
        expected_version=4,
        organization_id=snapshot.organization_id,
        actor_id=snapshot.actor_id,
        actor_role="viewer",
    )
    assert resumed.state == HarnessState.RUNNING
    assert resumed.version == 5


def test_manager_cannot_replan_another_actors_waiting_run():
    snapshot = make_snapshot(state=HarnessState.WAITING_FOR_USER, version=2)
    with pytest.raises(HarnessTransitionError, match="ACTOR_NOT_AUTHORIZED"):
        resume_run(
            snapshot,
            decision=HarnessUserDecision.REPLAN,
            expected_version=2,
            organization_id=snapshot.organization_id,
            actor_id=uuid4(),
            actor_role="manager",
        )


def test_manager_cannot_continue_another_actors_paused_run():
    snapshot = make_snapshot(state=HarnessState.PAUSED, version=2)
    with pytest.raises(HarnessTransitionError, match="ACTOR_NOT_AUTHORIZED"):
        resume_run(
            snapshot,
            decision=HarnessUserDecision.CONTINUE,
            expected_version=2,
            organization_id=snapshot.organization_id,
            actor_id=uuid4(),
            actor_role="admin",
        )


def test_manager_can_stop_another_actors_waiting_run():
    snapshot = make_snapshot(state=HarnessState.WAITING_FOR_USER, version=2)
    stopped = resume_run(
        snapshot,
        decision=HarnessUserDecision.STOP,
        expected_version=2,
        organization_id=snapshot.organization_id,
        actor_id=uuid4(),
        actor_role="manager",
    )
    assert stopped.state == HarnessState.CANCELLED


def test_authenticated_actor_can_stop_waiting_run():
    snapshot = make_snapshot(state=HarnessState.WAITING_FOR_USER)
    stopped = resume_run(
        snapshot,
        decision=HarnessUserDecision.STOP,
        expected_version=snapshot.version,
        organization_id=snapshot.organization_id,
        actor_id=snapshot.actor_id,
        actor_role="viewer",
    )
    assert stopped.state == HarnessState.CANCELLED


def test_resume_rejects_cross_tenant_or_unauthorized_actor():
    snapshot = make_snapshot(state=HarnessState.PAUSED)
    with pytest.raises(HarnessTransitionError, match="TENANT_SCOPE_MISMATCH"):
        resume_run(
            snapshot,
            decision=HarnessUserDecision.CONTINUE,
            expected_version=snapshot.version,
            organization_id=uuid4(),
            actor_id=snapshot.actor_id,
            actor_role="viewer",
        )
    with pytest.raises(HarnessTransitionError, match="ACTOR_NOT_AUTHORIZED"):
        resume_run(
            snapshot,
            decision=HarnessUserDecision.CONTINUE,
            expected_version=snapshot.version,
            organization_id=snapshot.organization_id,
            actor_id=uuid4(),
            actor_role="operator",
        )


def test_harness_approval_state_must_use_existing_approval_gate():
    snapshot = make_snapshot(state=HarnessState.WAITING_FOR_APPROVAL)
    with pytest.raises(HarnessTransitionError, match="APPROVAL_MUST_USE_APPROVAL_GATE"):
        resume_run(
            snapshot,
            decision=HarnessUserDecision.CONTINUE,
            expected_version=snapshot.version,
            organization_id=snapshot.organization_id,
            actor_id=snapshot.actor_id,
            actor_role="owner",
        )


def test_resume_rejects_stale_version():
    snapshot = make_snapshot(state=HarnessState.PAUSED, version=5)
    with pytest.raises(HarnessTransitionError, match="VERSION_CONFLICT"):
        resume_run(
            snapshot,
            decision=HarnessUserDecision.CONTINUE,
            expected_version=4,
            organization_id=snapshot.organization_id,
            actor_id=snapshot.actor_id,
            actor_role="viewer",
        )
