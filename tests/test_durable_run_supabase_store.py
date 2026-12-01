from uuid import uuid4

import pytest

from dang.core.durable_run import (
    DurableRunActorNotAuthorized,
    DurableRunIdentityConflict,
    DurableRunRecord,
    DurableRunStoreContractError,
    SupabaseDurableRunStore,
)
from dang.tools.supabase_execution_persistence import RunLease, RunLeaseOutcome


class PersistenceFake:
    def __init__(self, payload):
        self.payload = payload
        self.claim_args = None

    async def create_or_get_run(self, **kwargs):
        self.create_args = kwargs
        return self.payload

    async def claim_run(self, **kwargs):
        self.claim_args = kwargs
        return RunLease(outcome=RunLeaseOutcome.BUSY, run_id=kwargs["run_id"])


def make_payload(outcome="created"):
    org, actor, request = uuid4(), uuid4(), uuid4()
    return {
        "outcome": outcome,
        "run_id": str(uuid4()),
        "organization_id": str(org),
        "actor_id": str(actor),
        "request_id": str(request),
        "request_fingerprint": "sha256:v1:" + "a" * 64,
        "status": "queued",
    }


@pytest.mark.asyncio
async def test_supabase_store_maps_created_run_to_domain_record():
    payload = make_payload()
    persistence = PersistenceFake(payload)
    store = SupabaseDurableRunStore(persistence)

    record = await store.create_or_get_run(
        organization_id=uuid4(),
        actor_id=uuid4(),
        request_id=uuid4(),
        request_fingerprint=payload["request_fingerprint"],
    )

    assert isinstance(record, DurableRunRecord)
    assert record.run_id.hex == payload["run_id"].replace("-", "")
    assert record.status == "queued"


@pytest.mark.asyncio
async def test_supabase_store_maps_identity_conflict():
    store = SupabaseDurableRunStore(PersistenceFake({"outcome": "conflict"}))

    with pytest.raises(DurableRunIdentityConflict):
        await store.create_or_get_run(
            organization_id=uuid4(),
            actor_id=uuid4(),
            request_id=uuid4(),
            request_fingerprint="sha256:v1:" + "a" * 64,
        )


@pytest.mark.asyncio
async def test_supabase_store_rejects_non_member_actor():
    store = SupabaseDurableRunStore(PersistenceFake({"outcome": "forbidden"}))

    with pytest.raises(DurableRunActorNotAuthorized):
        await store.create_or_get_run(
            organization_id=uuid4(),
            actor_id=uuid4(),
            request_id=uuid4(),
            request_fingerprint="sha256:v1:" + "a" * 64,
        )


@pytest.mark.asyncio
async def test_supabase_store_fails_closed_on_unknown_outcome_or_bad_record():
    for payload in ({"outcome": "mystery"}, {"outcome": "created", "run_id": "bad"}):
        store = SupabaseDurableRunStore(PersistenceFake(payload))
        with pytest.raises(DurableRunStoreContractError):
            await store.create_or_get_run(
                organization_id=uuid4(),
                actor_id=uuid4(),
                request_id=uuid4(),
                request_fingerprint="sha256:v1:" + "a" * 64,
            )
