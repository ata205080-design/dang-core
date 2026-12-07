from uuid import uuid4

import pytest

from dang.core.durable_step_journal import (
    DurableStepJournal,
    DurableStepJournalError,
)


class StepPersistenceFake:
    def __init__(self):
        self.steps = []
        self.calls = []
        self.reject_write = False

    async def get_run_resume_state(self, *, organization_id, run_id):
        return {"run_id": str(run_id), "steps": list(self.steps)}

    async def record_run_step(self, **kwargs):
        self.calls.append(kwargs)
        if self.reject_write:
            return False
        index = kwargs["step_index"]
        row = {
            "step_index": index,
            "step_type": kwargs["step_type"],
            "status": kwargs["status"],
            "input_snapshot": kwargs["input_snapshot"],
            "output_snapshot": kwargs["output_snapshot"],
            "tool_key": kwargs["tool_key"],
            "idempotency_key": kwargs["idempotency_key"],
        }
        if index == len(self.steps):
            self.steps.append(row)
        else:
            self.steps[index] = row
        return True


@pytest.mark.asyncio
async def test_tool_intent_is_persisted_before_dispatch_with_digest_only_arguments():
    persistence = StepPersistenceFake()
    journal = DurableStepJournal(persistence)
    org_id, run_id, lease_token = uuid4(), uuid4(), uuid4()
    arguments = {"warehouse_id": "WH-1", "api_key": "do-not-store-this"}

    intent = await journal.begin_tool_step(
        organization_id=org_id,
        run_id=run_id,
        step_id="step_1",
        tool_id="inventory.read",
        tool_version="1.0",
        arguments=arguments,
        idempotency_key="a" * 64,
        lease_token=lease_token,
        execution_target_ref="api-inventory-v1",
    )

    assert intent.step_index == 0
    assert persistence.calls[0]["status"] == "running"
    assert persistence.calls[0]["step_type"] == "harness.tool_intent.v1"
    assert "api_key" not in str(persistence.calls[0]["input_snapshot"])
    assert "WH-1" not in str(persistence.calls[0]["input_snapshot"])
    assert len(persistence.calls[0]["input_snapshot"]["arguments_fingerprint"]) == 64


@pytest.mark.asyncio
async def test_tool_outcome_updates_the_same_step_with_result_digest_only():
    persistence = StepPersistenceFake()
    journal = DurableStepJournal(persistence)
    org_id, run_id, lease_token = uuid4(), uuid4(), uuid4()
    intent = await journal.begin_tool_step(
        organization_id=org_id,
        run_id=run_id,
        step_id="step_1",
        tool_id="inventory.read",
        tool_version="1.0",
        arguments={"warehouse_id": "WH-1"},
        idempotency_key="b" * 64,
        lease_token=lease_token,
    )

    await journal.finish_tool_step(
        intent,
        lease_token=lease_token,
        status="succeeded",
        result={"quantity": 12, "employee_email": "private@example.com"},
        external_execution_id="execution-123",
    )

    assert len(persistence.steps) == 1
    assert persistence.steps[0]["status"] == "succeeded"
    assert persistence.steps[0]["output_snapshot"]["result_fingerprint"]
    assert "private@example.com" not in str(persistence.steps[0]["output_snapshot"])


@pytest.mark.asyncio
async def test_unresolved_tool_intent_blocks_a_second_dispatch_intent():
    persistence = StepPersistenceFake()
    journal = DurableStepJournal(persistence)
    args = {
        "organization_id": uuid4(),
        "run_id": uuid4(),
        "step_id": "step_1",
        "tool_id": "inventory.read",
        "tool_version": "1.0",
        "arguments": {},
        "idempotency_key": "c" * 64,
        "lease_token": uuid4(),
    }
    await journal.begin_tool_step(**args)

    with pytest.raises(DurableStepJournalError, match="UNRESOLVED_INTENT"):
        await journal.begin_tool_step(**{**args, "step_id": "step_2"})

    assert len(persistence.calls) == 1


@pytest.mark.asyncio
async def test_outcome_requires_the_original_lease_token_and_persisted_write():
    persistence = StepPersistenceFake()
    journal = DurableStepJournal(persistence)
    lease_token = uuid4()
    intent = await journal.begin_tool_step(
        organization_id=uuid4(),
        run_id=uuid4(),
        step_id="step_1",
        tool_id="inventory.read",
        tool_version="1.0",
        arguments={},
        idempotency_key="d" * 64,
        lease_token=lease_token,
    )

    with pytest.raises(DurableStepJournalError, match="LEASE_TOKEN_MISMATCH"):
        await journal.finish_tool_step(
            intent, lease_token=uuid4(), status="succeeded", result={}
        )

    persistence.reject_write = True
    with pytest.raises(DurableStepJournalError, match="OUTCOME_WRITE_REJECTED"):
        await journal.finish_tool_step(
            intent, lease_token=lease_token, status="succeeded", result={}
        )


@pytest.mark.asyncio
async def test_accepted_tool_attaches_external_execution_id_without_completing_intent():
    persistence = StepPersistenceFake()
    journal = DurableStepJournal(persistence)
    lease_token = uuid4()
    intent = await journal.begin_tool_step(
        organization_id=uuid4(),
        run_id=uuid4(),
        step_id="step_accepted",
        tool_id="inventory.reserve",
        tool_version="1.0",
        arguments={"sku": "SKU-1"},
        idempotency_key="9" * 64,
        lease_token=lease_token,
        execution_target_ref="api-inventory-v1",
    )

    await journal.attach_external_execution(
        intent,
        lease_token=lease_token,
        external_execution_id="provider-execution-42",
    )

    assert persistence.steps[0]["status"] == "running"
    assert persistence.calls[-1]["external_execution_id"] == "provider-execution-42"
    assert persistence.steps[0]["output_snapshot"]["status"] == "accepted"
