from uuid import uuid4

import pytest

from dang.tools.recovery import ExternalExecutionState, RecoveryAction, RecoveryPlan
from dang.tools.recovery_actions import SupabaseRecoveryActionHandler
from dang.tools.supabase_execution_persistence import RunLease, RunLeaseOutcome


class PersistenceFake:
    def __init__(self, state):
        self.state = state
        self.saved = []

    async def get_run_resume_state(self, **kwargs):
        return self.state

    async def record_run_step(self, **kwargs):
        self.saved.append(kwargs)
        return True


class ObserverFake:
    async def get_execution_state(self, **kwargs):
        return ExternalExecutionState(
            status="success", result_available=True, evidence_reference="n8n://wf/executions/123"
        )


class VerifierFake:
    def __init__(self, verified=True):
        self.verified = verified
        self.calls = []

    async def verify_effect(self, **kwargs):
        self.calls.append(kwargs)
        return self.verified


def make_handler(verified=True):
    org_id, run_id, token = uuid4(), uuid4(), uuid4()
    step = {
        "step_index": 0, "step_type": "tool", "tool_key": "inventory.lookup",
        "workflow_id": "wf", "status": "running", "input_snapshot": {"sku": "A"},
        "output_snapshot": {}, "idempotency_key": "idem-1",
        "external_execution_id": "123",
    }
    persistence = PersistenceFake({"steps": [step]})
    verifier = VerifierFake(verified=verified)
    handler = SupabaseRecoveryActionHandler(
        persistence=persistence, observer=ObserverFake(), verifier=verifier
    )
    plan = RecoveryPlan(
        run_id=run_id, action=RecoveryAction.VERIFY_EXTERNAL_RESULT,
        next_step_index=0, external_execution_id="123", organization_id=org_id,
    )
    lease = RunLease(
        outcome=RunLeaseOutcome.ACQUIRED, run_id=run_id, lease_token=token, worker_id="worker"
    )
    return handler, persistence, verifier, plan, lease


@pytest.mark.asyncio
async def test_handler_persists_success_only_after_independent_business_verification():
    handler, persistence, verifier, plan, lease = make_handler()
    detail = await handler.handle(plan=plan, lease=lease)
    assert detail.startswith("verified:")
    assert verifier.calls[0]["organization_id"] == plan.organization_id
    assert persistence.saved[0]["status"] == "succeeded"
    assert persistence.saved[0]["lease_token"] == lease.lease_token


@pytest.mark.asyncio
async def test_handler_defers_when_business_effect_is_not_verified():
    handler, persistence, _, plan, lease = make_handler(verified=False)
    detail = await handler.handle(plan=plan, lease=lease)
    assert detail.startswith("deferred:")
    assert persistence.saved == []


@pytest.mark.asyncio
async def test_handler_never_dispatches_pending_steps():
    handler, persistence, _, plan, lease = make_handler()
    plan = RecoveryPlan(
        run_id=plan.run_id, action=RecoveryAction.START_PENDING_STEP,
        next_step_index=0, organization_id=plan.organization_id,
    )
    detail = await handler.handle(plan=plan, lease=lease)
    assert detail.startswith("deferred:")
    assert persistence.saved == []


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", [RunLeaseOutcome.BUSY, RunLeaseOutcome.LOST])
async def test_handler_rejects_non_acquired_lease_even_with_token(outcome):
    handler, persistence, _, plan, lease = make_handler()
    invalid_lease = RunLease(
        outcome=outcome, run_id=lease.run_id,
        lease_token=lease.lease_token, worker_id=lease.worker_id,
    )
    with pytest.raises(ValueError, match="acquired run lease"):
        await handler.handle(plan=plan, lease=invalid_lease)
    assert persistence.saved == []



@pytest.mark.asyncio
async def test_handler_rejects_evidence_reference_for_different_execution():
    handler, persistence, verifier, plan, lease = make_handler()

    class MismatchedEvidenceObserver:
        async def get_execution_state(self, **kwargs):
            return ExternalExecutionState(
                status="success",
                result_available=True,
                evidence_reference="n8n://another-workflow/executions/other-id",
            )

    handler._observer = MismatchedEvidenceObserver()
    detail = await handler.handle(plan=plan, lease=lease)

    assert detail.startswith("deferred:")
    assert "correctly scoped evidence" in detail
    assert verifier.calls == []
    assert persistence.saved == []
