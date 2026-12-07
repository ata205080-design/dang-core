from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from dang.tools.recovery import ExternalExecutionState, RecoveryAction
from dang.tools.recovery_runtime import build_recovery_batch_runner


class SupabaseClientFake:
    def __init__(self):
        self.calls = []

    async def rpc(self, function_name, payload):
        self.calls.append((function_name, payload))
        if function_name == "list_recoverable_agent_runs":
            return []
        raise AssertionError(f"Unexpected recovery RPC: {function_name}")


class ExecutionObserverFake:
    async def get_execution_state(self, *, execution_target_ref, execution_id):
        raise AssertionError("This recovery state must not query an external provider")


class EffectVerifierFake:
    async def verify_effect(self, **kwargs):
        raise AssertionError("This recovery state must not verify business effects")


@pytest.mark.asyncio
async def test_factory_composes_real_recovery_runner_without_starting_external_work():
    client = SupabaseClientFake()
    runner = build_recovery_batch_runner(
        supabase_client=client,
        execution_observer=ExecutionObserverFake(),
        effect_verifier=EffectVerifierFake(),
        worker_id=f"recovery-test-{uuid4()}",
        max_concurrency=2,
        batch_limit=7,
    )

    result = await runner.run_batch()

    assert result.items == ()
    assert len(client.calls) == 1
    assert client.calls[0][0] == "list_recoverable_agent_runs"
    assert client.calls[0][1] == {"p_limit": 7}


class PopulatedSupabaseClientFake:
    def __init__(self, organization_id, run_id, lease_token):
        self.organization_id = organization_id
        self.run_id = run_id
        self.lease_token = lease_token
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
                "expires_at": (datetime.now(UTC) + timedelta(seconds=60)).isoformat(),
            }
        if function_name == "get_agent_run_resume_state":
            return {"steps": []}
        if function_name == "release_agent_run_lease":
            return True
        raise AssertionError(f"Unexpected recovery RPC: {function_name}")


@pytest.mark.asyncio
async def test_factory_processes_non_empty_batch_with_tenant_scoped_lease_and_release():
    organization_id, run_id, lease_token = uuid4(), uuid4(), uuid4()
    client = PopulatedSupabaseClientFake(organization_id, run_id, lease_token)
    worker_id = f"recovery-test-{uuid4()}"
    runner = build_recovery_batch_runner(
        supabase_client=client,
        execution_observer=ExecutionObserverFake(),
        effect_verifier=EffectVerifierFake(),
        worker_id=worker_id,
        max_concurrency=1,
        batch_limit=3,
    )

    result = await runner.run_batch()

    assert result.discovered == 1
    assert result.processed == 1
    assert len(result.items) == 1
    item = result.items[0]
    assert item.error is None
    assert item.result is not None
    assert item.result.outcome == "deferred"
    assert item.result.plan is not None
    assert item.result.plan.action == RecoveryAction.NO_STEPS

    rpc_names = [name for name, _ in client.calls]
    assert rpc_names == [
        "list_recoverable_agent_runs",
        "claim_agent_run",
        "get_agent_run_resume_state",
        "release_agent_run_lease",
    ]

    for name, payload in client.calls[1:]:
        assert payload["p_organization_id"] == str(organization_id)
        assert payload["p_run_id"] == str(run_id)

    claim_payload = client.calls[1][1]
    assert claim_payload["p_worker_id"] == worker_id
    release_payload = client.calls[3][1]
    assert release_payload["p_worker_id"] == worker_id
    assert release_payload["p_lease_token"] == str(lease_token)


class SuccessfulExecutionObserverFake:
    def __init__(self):
        self.calls = []

    async def get_execution_state(self, *, execution_target_ref, execution_id):
        self.calls.append((execution_target_ref, execution_id))
        return ExternalExecutionState(
            status="success",
            result_available=True,
            evidence_reference=f"external://{execution_target_ref}/executions/{execution_id}",
        )


class RejectingBusinessEffectVerifierFake:
    def __init__(self):
        self.calls = []

    async def verify_effect(self, **kwargs):
        self.calls.append(kwargs)
        return False


class AcceptingBusinessEffectVerifierFake:
    def __init__(self):
        self.calls = []

    async def verify_effect(self, **kwargs):
        self.calls.append(kwargs)
        return True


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
                "expires_at": (datetime.now(UTC) + timedelta(seconds=60)).isoformat(),
            }
        if function_name == "get_agent_run_resume_state":
            return {"steps": [self.step]}
        if function_name == "record_agent_run_step":
            return True
        if function_name == "release_agent_run_lease":
            return True
        raise AssertionError(f"Unexpected recovery RPC: {function_name}")


def make_running_step():
    return {
        "step_index": 0,
        "step_type": "tool",
        "tool_key": "inventory.lookup",
        "execution_target_ref": "workflow-42",
        "status": "running",
        "input_snapshot": {"sku": "SKU-42"},
        "output_snapshot": {},
        "idempotency_key": "idem-42",
        "external_execution_id": "execution-42",
    }


@pytest.mark.asyncio
async def test_running_step_is_not_marked_succeeded_without_independent_effect_proof():
    organization_id, run_id, lease_token = uuid4(), uuid4(), uuid4()
    step = make_running_step()
    client = RunningStepSupabaseClientFake(
        organization_id, run_id, lease_token, step
    )
    observer = SuccessfulExecutionObserverFake()
    verifier = RejectingBusinessEffectVerifierFake()
    runner = build_recovery_batch_runner(
        supabase_client=client,
        execution_observer=observer,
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


@pytest.mark.asyncio
async def test_running_step_is_completed_only_after_independent_effect_proof():
    organization_id, run_id, lease_token = uuid4(), uuid4(), uuid4()
    step = make_running_step()
    client = RunningStepSupabaseClientFake(
        organization_id, run_id, lease_token, step
    )
    observer = SuccessfulExecutionObserverFake()
    verifier = AcceptingBusinessEffectVerifierFake()
    worker_id = f"recovery-test-{uuid4()}"
    runner = build_recovery_batch_runner(
        supabase_client=client,
        execution_observer=observer,
        effect_verifier=verifier,
        worker_id=worker_id,
        max_concurrency=1,
        batch_limit=1,
    )

    result = await runner.run_batch()

    assert result.discovered == 1
    assert result.processed == 1
    item = result.items[0]
    assert item.error is None
    assert item.result is not None
    assert item.result.outcome == "handled"
    assert item.result.detail.startswith("verified:")
    assert len(verifier.calls) == 1

    record_calls = [
        payload for name, payload in client.calls
        if name == "record_agent_run_step"
    ]
    assert len(record_calls) == 1
    saved = record_calls[0]
    assert saved["p_organization_id"] == str(organization_id)
    assert saved["p_run_id"] == str(run_id)
    assert saved["p_step_index"] == 0
    assert saved["p_status"] == "succeeded"
    assert saved["p_lease_token"] == str(lease_token)
    assert saved["p_external_execution_id"] == "execution-42"
    assert saved["p_input_snapshot"] == {"sku": "SKU-42"}
    assert saved["p_output_snapshot"]["recovery_verification"]["verified"] is True
    assert saved["p_output_snapshot"]["recovery_verification"]["evidence_reference"] == (
        "external://workflow-42/executions/execution-42"
    )

    rpc_names = [name for name, _ in client.calls]
    assert rpc_names[-1] == "release_agent_run_lease"
    release_payload = client.calls[-1][1]
    assert release_payload["p_worker_id"] == worker_id
    assert release_payload["p_lease_token"] == str(lease_token)
