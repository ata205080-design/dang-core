from uuid import uuid4

import pytest

from dang.tools.recovery_candidates import SupabaseRecoveryCandidateSource


class SupabaseClientFake:
    def __init__(self, response):
        self.response = response
        self.calls = []

    async def rpc(self, function_name, payload):
        self.calls.append((function_name, payload))
        return self.response


@pytest.mark.asyncio
async def test_candidate_source_calls_service_rpc_and_parses_tenant_scoped_ids():
    organization_id, run_id = uuid4(), uuid4()
    client = SupabaseClientFake(
        [{"organization_id": str(organization_id), "run_id": str(run_id)}]
    )
    source = SupabaseRecoveryCandidateSource(client)

    candidates = await source.list_candidates(limit=17)

    assert client.calls == [
        ("list_recoverable_agent_runs", {"p_limit": 17})
    ]
    assert len(candidates) == 1
    assert candidates[0].organization_id == organization_id
    assert candidates[0].run_id == run_id


@pytest.mark.asyncio
async def test_candidate_source_rejects_non_list_payload():
    source = SupabaseRecoveryCandidateSource(SupabaseClientFake({"items": []}))

    with pytest.raises(TypeError, match="must return a list"):
        await source.list_candidates(limit=10)


@pytest.mark.asyncio
async def test_candidate_source_rejects_invalid_identifiers():
    source = SupabaseRecoveryCandidateSource(
        SupabaseClientFake([{"organization_id": "not-a-uuid", "run_id": str(uuid4())}])
    )

    with pytest.raises(ValueError, match="invalid identifiers"):
        await source.list_candidates(limit=10)


@pytest.mark.asyncio
async def test_candidate_source_rejects_duplicate_tenant_run_pairs():
    organization_id, run_id = uuid4(), uuid4()
    row = {"organization_id": str(organization_id), "run_id": str(run_id)}
    source = SupabaseRecoveryCandidateSource(SupabaseClientFake([row, row]))

    with pytest.raises(ValueError, match="duplicate"):
        await source.list_candidates(limit=10)


@pytest.mark.asyncio
async def test_candidate_source_rejects_rpc_limit_overrun():
    source = SupabaseRecoveryCandidateSource(
        SupabaseClientFake(
            [
                {"organization_id": str(uuid4()), "run_id": str(uuid4())}
                for _ in range(3)
            ]
        )
    )

    with pytest.raises(ValueError, match="exceeded"):
        await source.list_candidates(limit=2)


@pytest.mark.asyncio
async def test_candidate_source_validates_requested_limit_before_rpc():
    client = SupabaseClientFake([])
    source = SupabaseRecoveryCandidateSource(client)

    with pytest.raises(ValueError, match="between 1 and 100"):
        await source.list_candidates(limit=101)

    assert client.calls == []
