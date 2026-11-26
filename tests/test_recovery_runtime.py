from uuid import uuid4

import pytest

from dang.tools.recovery_runtime import build_recovery_batch_runner


class SupabaseClientFake:
    def __init__(self):
        self.calls = []

    async def rpc(self, function_name, payload):
        self.calls.append((function_name, payload))
        if function_name == "list_recoverable_agent_runs":
            return []
        raise AssertionError(f"Unexpected recovery RPC: {function_name}")


class N8nObserverFake:
    async def get_execution_state(self, *, workflow_id, execution_id):
        raise AssertionError("An empty recovery batch must not query n8n")


class EffectVerifierFake:
    async def verify_effect(self, **kwargs):
        raise AssertionError("An empty recovery batch must not verify business effects")


@pytest.mark.asyncio
async def test_factory_composes_real_recovery_runner_without_starting_external_work():
    client = SupabaseClientFake()
    runner = build_recovery_batch_runner(
        supabase_client=client,
        n8n_observer=N8nObserverFake(),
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
