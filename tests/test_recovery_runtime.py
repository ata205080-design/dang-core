from uuid import uuid4

import pytest

from dang.tools.recovery import ExternalExecutionState
from dang.tools.recovery_runtime import build_recovery_batch_runner


class SuccessfulN8nObserverFake:
    def __init__(self):
        self.calls = []

    async def get_execution_state(self, *, workflow_id, execution_id):
        self.calls.append((workflow_id, execution_id))
        return ExternalExecutionState(
            status="success",
            result_available=True,
            evidence_reference=f"n8n://{workflow_id}/executions/{execution_id}",
        )


class RejectingBusinessEffectVerifierFake:
    def __init__(self):
        self.calls = []

    async def verify_effect(self, **kwargs):
        self.calls.append(kwargs)
        return False


class RunningStepSupabaseClientFake:
    def __init__(self, organization_id, run_id, lease_token, step):
        self.organization_id = organization_id
        self.run_id = run_id
        self.lease_token = lease_token
        self.step = step
        self.calls = []

    async def rpc(self, function_name, payload):
        self.calls.append((function_name, payload))
        if function_name == "list_recoverable_agent_runs":
            return [{
                "organization_id": str(self.organization_id),
                "run_id": str(self.run_id),
            }]
        if function_name == "claim_agent_run":
            return {
                "outcome": "acquired",
                "worker_id": payload["p_worker_id"],
                "lease_token": str(self.lease_token),
                "expires_at": "2026-11-26T20:00:00+00:00",
            }
        if function_name == "get_agent_run_resume_state":
            return {"steps": [self.step]}
        if function_name == "release_agent_run_lease":
            return True
        raise AssertionError(f"Unexpected recovery RPC: {function_name}")


@pytest.mark.asyncio
async def test_running_step_is_not_marked_succeeded_without_independent_effect_proof():
    organization_id, run_id, lease_token = uuid4(), uuid4(), uuid4()
    step = {
        "step_index": 0,
        "step_type": "tool",
        "tool_key": "inventory.lookup",
        "workflow_id": "workflow-42",
        "status": "running",
        "input_snapshot": {"sku": "SKU-42"},
        "output_snapshot": {},
        "idempotency_key": "idem-42",
        "external_execution_id": "execution-42",
    }
    client = RunningStepSupabaseClientFake(
        organization_id, run_id, lease_token, step
    )
    observer = SuccessfulN8nObserverFake()
    verifier = RejectingBusinessEffectVerifierFake()
    runner = build_recovery_batch_runner(
        supabase_client=client,
        n8n_observer=observer,
        effect_verifier=verifier,
        worker_id=f"recovery-test-{uuid4()}",
        max_concurrency=1,
        batch_limit=1,
    )

    result = await runner.run_batch()

    assert result.discovered == 1
    assert result.processed == 1
    item = result.items[0]
    assert item.error is None
    assert item.result is not None
    assert item.result.outcome == "deferred"
    assert "not independently verified" in item.result.detail

    assert observer.calls == [
        ("workflow-42", "execution-42"),
        ("workflow-42", "execution-42"),
    ]
    assert len(verifier.calls) == 1
    assert verifier.calls[0]["organization_id"] == organization_id
    assert verifier.calls[0]["run_id"] == run_id
    assert verifier.calls[0]["step"] == step

    rpc_names = [name for name, _ in client.calls]
    assert rpc_names == [
        "list_recoverable_agent_runs",
        "claim_agent_run",
        "get_agent_run_resume_state",
        "get_agent_run_resume_state",
        "release_agent_run_lease",
    ]
    assert "record_agent_run_step" not in rpc_names
