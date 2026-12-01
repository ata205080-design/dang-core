from uuid import uuid4

import pytest

from dang.tools.recovery_verifiers import ToolEffectVerifierRegistry


class VerifierFake:
    def __init__(self, result=True):
        self.result = result
        self.calls = []

    async def verify_effect(self, **kwargs):
        self.calls.append(kwargs)
        return self.result


@pytest.mark.asyncio
async def test_registry_fails_closed_for_unregistered_tool():
    registry = ToolEffectVerifierRegistry({})
    verified = await registry.verify_effect(
        organization_id=uuid4(), run_id=uuid4(),
        step={"tool_key": "unknown.tool"}, evidence_reference="provider://target/executions/1",
    )
    assert verified is False


@pytest.mark.asyncio
async def test_registry_routes_to_exact_tool_verifier_with_tenant_scope():
    verifier = VerifierFake()
    registry = ToolEffectVerifierRegistry({"inventory.lookup": verifier})
    org_id, run_id = uuid4(), uuid4()
    verified = await registry.verify_effect(
        organization_id=org_id, run_id=run_id,
        step={"tool_key": "inventory.lookup"},
        evidence_reference="provider://target/executions/1",
    )
    assert verified is True
    assert len(verifier.calls) == 1
    assert verifier.calls[0]["organization_id"] == org_id
    assert verifier.calls[0]["run_id"] == run_id


@pytest.mark.asyncio
async def test_registry_rejects_verifier_results_other_than_true():
    registry = ToolEffectVerifierRegistry({"inventory.lookup": VerifierFake(result=1)})
    verified = await registry.verify_effect(
        organization_id=uuid4(), run_id=uuid4(),
        step={"tool_key": "inventory.lookup"}, evidence_reference="provider://target/executions/1",
    )
    assert verified is False
