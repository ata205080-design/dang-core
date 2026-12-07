from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from dang.core.durable_run import (
    DurableRunCoordinator,
    DurableRunIdentityConflict,
)
from dang.tools.supabase_execution_persistence import (
    AgentRunCreateOutcome,
    AgentRunCreateResult,
    RunLease,
    RunLeaseOutcome,
)


class DurableRunStoreFake:
    def __init__(self, *, accepted=None, lease=None):
        self.accepted = accepted or AgentRunCreateResult(
            AgentRunCreateOutcome.CREATED, uuid4(), "queued"
        )
        self.lease = lease or RunLease(
            RunLeaseOutcome.ACQUIRED,
            self.accepted.run_id,
            uuid4(),
            "worker-1",
            datetime.now(UTC) + timedelta(seconds=60),
        )
        self.accept_calls = []
        self.claim_calls = []

    async def create_or_get_agent_run(self, **kwargs):
        self.accept_calls.append(kwargs)
        return self.accepted

    async def claim_run(self, **kwargs):
        self.claim_calls.append(kwargs)
        return self.lease


@pytest.mark.asyncio
async def test_durable_run_coordinator_accepts_then_claims_with_digest_only():
    store = DurableRunStoreFake()
    coordinator = DurableRunCoordinator(store=store, worker_id=" worker-1 ", lease_seconds=45)
    organization_id, actor_id, request_id = uuid4(), uuid4(), uuid4()

    result = await coordinator.begin(
        organization_id=organization_id,
        actor_id=actor_id,
        request_id=request_id,
        user_request="Find warehouse stock",
        language="en",
        data_classification="internal",
        knowledge_context="warehouse context",
        conversation_context="previous user turn",
    )

    assert result.outcome == "acquired"
    assert result.record.run_id == store.accepted.run_id
    assert result.lease.lease_token == store.lease.lease_token
    assert store.accept_calls[0]["organization_id"] == organization_id
    assert store.accept_calls[0]["actor_id"] == actor_id
    assert len(store.accept_calls[0]["request_fingerprint"]) == 64
    assert store.accept_calls[0]["fingerprint_version"] == 1
    assert store.claim_calls[0]["run_id"] == result.record.run_id
    assert store.claim_calls[0]["lease_seconds"] == 45


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "outcome",
    [AgentRunCreateOutcome.CONFLICT, AgentRunCreateOutcome.ACTOR_CONFLICT],
)
async def test_durable_run_conflict_never_claims_lease(outcome):
    store = DurableRunStoreFake(accepted=AgentRunCreateResult(outcome))
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-1")

    with pytest.raises(DurableRunIdentityConflict):
        await coordinator.begin(
            organization_id=uuid4(),
            actor_id=uuid4(),
            request_id=uuid4(),
            user_request="Find warehouse stock",
            language="en",
        )
    assert store.claim_calls == []


@pytest.mark.asyncio
async def test_durable_run_busy_lease_does_not_authorize_execution():
    accepted = AgentRunCreateResult(AgentRunCreateOutcome.REPLAYED, uuid4(), "running")
    store = DurableRunStoreFake(
        accepted=accepted,
        lease=RunLease(RunLeaseOutcome.BUSY, accepted.run_id),
    )
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-1")

    result = await coordinator.begin(
        organization_id=uuid4(),
        actor_id=uuid4(),
        request_id=uuid4(),
        user_request="Find warehouse stock",
        language="en",
    )

    assert result.outcome == "busy"
    assert result.lease is None


@pytest.mark.asyncio
async def test_durable_run_terminal_replay_does_not_claim_lease():
    accepted = AgentRunCreateResult(AgentRunCreateOutcome.REPLAYED, uuid4(), "succeeded")
    store = DurableRunStoreFake(accepted=accepted)
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-1")

    result = await coordinator.begin(
        organization_id=uuid4(),
        actor_id=uuid4(),
        request_id=uuid4(),
        user_request="Find warehouse stock",
        language="en",
    )

    assert result.outcome == "terminal"
    assert store.claim_calls == []


@pytest.mark.asyncio
async def test_durable_run_invalid_request_is_rejected_before_persistence():
    store = DurableRunStoreFake()
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-1")

    with pytest.raises(ValueError, match="user_request"):
        await coordinator.begin(
            organization_id=uuid4(),
            actor_id=uuid4(),
            request_id=uuid4(),
            user_request="",
            language="en",
        )
    assert store.accept_calls == []
    assert store.claim_calls == []
