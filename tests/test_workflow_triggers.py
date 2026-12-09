from uuid import uuid4

import pytest

from dang.workflows.triggers import (
    InternalWorkflowEvent,
    TrustedWorkflowPrincipal,
    WorkflowTriggerService,
)


class WorkflowEngineFake:
    def __init__(self):
        self.calls = []
        self.run_id = uuid4()

    async def start_run(self, **kwargs):
        self.calls.append(kwargs)
        return self.run_id


@pytest.mark.asyncio
async def test_manual_trigger_uses_server_resolved_tenant_and_actor():
    engine = WorkflowEngineFake()
    service = WorkflowTriggerService(engine)
    principal = TrustedWorkflowPrincipal(
        organization_id=uuid4(),
        actor_user_id=uuid4(),
    )
    registry_id, version_id, request_id = uuid4(), uuid4(), uuid4()

    result = await service.admit_manual(
        principal=principal,
        workflow_registry_id=registry_id,
        definition_version_id=version_id,
        request_id=request_id,
        idempotency_key="request-123",
        input_digest="a" * 64,
    )

    assert result == engine.run_id
    assert engine.calls == [{
        "organization_id": principal.organization_id,
        "workflow_registry_id": registry_id,
        "definition_version_id": version_id,
        "trigger_kind": "manual",
        "trigger_ref": f"manual:{request_id}",
        "actor_user_id": principal.actor_user_id,
        "idempotency_key": "request-123",
        "trigger_context_digest": "a" * 64,
    }]


@pytest.mark.asyncio
async def test_internal_event_uses_digest_only_and_stable_event_identity():
    engine = WorkflowEngineFake()
    service = WorkflowTriggerService(engine)
    event = InternalWorkflowEvent(
        organization_id=uuid4(),
        event_type="inventory.stock_changed",
        event_id="evt-2026-001",
        payload_digest="b" * 64,
        actor_user_id=None,
    )
    registry_id, version_id = uuid4(), uuid4()

    result = await service.admit_internal_event(
        event=event,
        workflow_registry_id=registry_id,
        definition_version_id=version_id,
    )

    assert result == engine.run_id
    call = engine.calls[0]
    assert call["trigger_kind"] == "event"
    assert call["trigger_ref"] == "event:inventory.stock_changed:evt-2026-001"
    assert call["organization_id"] == event.organization_id
    assert call["actor_user_id"] is None
    assert call["idempotency_key"] == event.event_id
    assert call["trigger_context_digest"] == event.payload_digest
    assert "payload" not in call


def test_internal_event_rejects_untrusted_or_unbounded_fields():
    with pytest.raises(ValueError, match="event_type"):
        InternalWorkflowEvent(
            organization_id=uuid4(),
            event_type="Inventory Stock Changed",
            event_id="evt-1",
            payload_digest="c" * 64,
        )
    with pytest.raises(ValueError, match="payload_digest"):
        InternalWorkflowEvent(
            organization_id=uuid4(),
            event_type="inventory.stock_changed",
            event_id="evt-1",
            payload_digest="not-a-digest",
        )


@pytest.mark.asyncio
async def test_trigger_service_rejects_raw_event_mapping():
    engine = WorkflowEngineFake()
    service = WorkflowTriggerService(engine)

    with pytest.raises(ValueError, match="trusted InternalWorkflowEvent"):
        await service.admit_internal_event(
            event={
                "organization_id": str(uuid4()),
                "event_type": "inventory.stock_changed",
                "event_id": "evt-1",
                "payload_digest": "d" * 64,
            },
            workflow_registry_id=uuid4(),
            definition_version_id=uuid4(),
        )
    assert engine.calls == []
