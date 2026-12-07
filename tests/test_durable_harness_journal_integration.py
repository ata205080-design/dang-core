from uuid import uuid4

import pytest

from dang.core.durable_step_journal import DurableStepJournal, DurableStepJournalError
from dang.core.harness import HarnessSnapshot, HarnessState
from dang.core.harness_persistence import SupabaseHarnessCheckpointStore


class CombinedRunStepStore:
    def __init__(self, *, run_id, lease_token):
        self.run_id = run_id
        self.lease_token = lease_token
        self.steps = []

    async def get_run_resume_state(self, *, organization_id, run_id):
        if run_id != self.run_id:
            return None
        return {"run_id": str(run_id), "steps": list(self.steps)}

    async def record_run_step(self, **kwargs):
        if kwargs["lease_token"] != self.lease_token:
            return False
        index = kwargs["step_index"]
        row = {
            "step_index": index,
            "step_type": kwargs["step_type"],
            "status": kwargs["status"],
            "input_snapshot": kwargs["input_snapshot"],
            "output_snapshot": kwargs["output_snapshot"],
            "tool_key": kwargs.get("tool_key"),
            "idempotency_key": kwargs.get("idempotency_key"),
        }
        if index == len(self.steps):
            self.steps.append(row)
        elif 0 <= index < len(self.steps):
            self.steps[index] = row
        else:
            return False
        return True


def make_snapshot(*, run_id, organization_id, actor_id, request_id, version, checkpoint):
    return HarnessSnapshot(
        run_id=run_id,
        organization_id=organization_id,
        actor_id=actor_id,
        request_id=request_id,
        state=HarnessState.RUNNING,
        version=version,
        checkpoint_version=version - 1,
        checkpoint=checkpoint,
    )


@pytest.mark.asyncio
async def test_checkpoint_and_tool_journal_share_one_monotonic_run_step_sequence():
    run_id, organization_id, actor_id, request_id, lease_token = (
        uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
    )
    store = CombinedRunStepStore(run_id=run_id, lease_token=lease_token)
    checkpoints = SupabaseHarnessCheckpointStore(store)
    journal = DurableStepJournal(store)
    checkpoint_one = make_snapshot(
        run_id=run_id,
        organization_id=organization_id,
        actor_id=actor_id,
        request_id=request_id,
        version=2,
        checkpoint={"plan_step": 0},
    )
    await checkpoints.save(checkpoint_one, lease_token=lease_token)

    intent = await journal.begin_tool_step(
        organization_id=organization_id,
        run_id=run_id,
        step_id="step_1",
        tool_id="inventory.read",
        tool_version="1",
        arguments={"warehouse": "A"},
        idempotency_key="e" * 64,
        lease_token=lease_token,
    )
    await journal.finish_tool_step(
        intent,
        lease_token=lease_token,
        status="succeeded",
        result={"quantity": 7},
    )

    checkpoint_two = make_snapshot(
        run_id=run_id,
        organization_id=organization_id,
        actor_id=actor_id,
        request_id=request_id,
        version=3,
        checkpoint={"plan_step": 1, "completed_steps": ["step_1"]},
    )
    await checkpoints.save(checkpoint_two, lease_token=lease_token)

    assert [step["step_index"] for step in store.steps] == [0, 1, 2]
    assert store.steps[0]["step_type"] == "harness.checkpoint.v1"
    assert store.steps[1]["step_type"] == "harness.tool_intent.v1"
    assert store.steps[1]["status"] == "succeeded"
    assert store.steps[2]["step_type"] == "harness.checkpoint.v1"
    restored = await checkpoints.load_latest(
        organization_id=organization_id, run_id=run_id
    )
    assert restored == checkpoint_two


@pytest.mark.asyncio
async def test_crash_after_tool_intent_restores_prior_checkpoint_and_blocks_replay():
    run_id, organization_id, actor_id, request_id, lease_token = (
        uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
    )
    store = CombinedRunStepStore(run_id=run_id, lease_token=lease_token)
    checkpoints = SupabaseHarnessCheckpointStore(store)
    journal = DurableStepJournal(store)
    prior_checkpoint = make_snapshot(
        run_id=run_id,
        organization_id=organization_id,
        actor_id=actor_id,
        request_id=request_id,
        version=2,
        checkpoint={"next_step": "step_1"},
    )
    await checkpoints.save(prior_checkpoint, lease_token=lease_token)

    await journal.begin_tool_step(
        organization_id=organization_id,
        run_id=run_id,
        step_id="step_1",
        tool_id="inventory.reserve",
        tool_version="1",
        arguments={"sku": "SKU-1"},
        idempotency_key="f" * 64,
        lease_token=lease_token,
    )

    restored = await checkpoints.load_latest(
        organization_id=organization_id, run_id=run_id
    )
    assert restored == prior_checkpoint
    with pytest.raises(DurableStepJournalError, match="UNRESOLVED_INTENT"):
        await journal.begin_tool_step(
            organization_id=organization_id,
            run_id=run_id,
            step_id="step_1-retry",
            tool_id="inventory.reserve",
            tool_version="1",
            arguments={"sku": "SKU-1"},
            idempotency_key="f" * 64,
            lease_token=lease_token,
        )
