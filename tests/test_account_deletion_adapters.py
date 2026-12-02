from datetime import UTC, datetime
from uuid import uuid4

import pytest

from dang.privacy.adapters import SupabaseDeletionResourceAdapter, build_supabase_deletion_adapters
from dang.privacy.manifest import USER_DELETION_REQUIRED_RESOURCES, USER_DELETION_RESOURCE_ORDER
from dang.privacy.queue import AccountDeletionJob
from dang.privacy.worker import ResourceInventory

USER_ID = uuid4()
JOB = AccountDeletionJob(uuid4(), USER_ID, uuid4(), datetime.now(UTC), 1)


class RpcFake:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def rpc(self, name, params):
        self.calls.append((name, params))
        return self.responses.pop(0)


@pytest.mark.asyncio
async def test_adapter_inventory_maps_the_database_contract():
    client = RpcFake([{
        "resource_key": "profile",
        "record_count": 2,
        "disposition": "delete",
        "retention_basis": None,
        "block_reason": None,
    }])
    adapter = SupabaseDeletionResourceAdapter(client=client, resource_key="profile")
    result = await adapter.inventory(USER_ID)
    assert result == ResourceInventory("profile", 2, "delete")
    assert client.calls == [("inventory_account_deletion_resource", {
        "p_user_id": str(USER_ID), "p_resource_key": "profile"
    })]


@pytest.mark.asyncio
async def test_adapter_inventory_maps_block_reasons():
    client = RpcFake([{
        "resource_key": "organization_conversations",
        "record_count": 1,
        "disposition": "block",
        "retention_basis": None,
        "block_reason": "organization_conversation_handoff_required",
    }])
    result = await SupabaseDeletionResourceAdapter(
        client=client, resource_key="organization_conversations"
    ).inventory(USER_ID)
    assert result.disposition == "block"
    assert result.block_reason == "organization_conversation_handoff_required"


@pytest.mark.asyncio
async def test_adapter_rejects_malformed_inventory_payload():
    client = RpcFake([{"resource_key": "profile", "record_count": True, "disposition": "delete"}])
    with pytest.raises(TypeError):
        await SupabaseDeletionResourceAdapter(client=client, resource_key="profile").inventory(USER_ID)


@pytest.mark.asyncio
async def test_adapter_delete_and_anonymize_use_fenced_rpc_arguments():
    client = RpcFake([1, 2])
    adapter = SupabaseDeletionResourceAdapter(client=client, resource_key="profile")
    assert await adapter.delete(JOB, 1) == 1
    assert await adapter.anonymize(JOB, 2) == 2
    assert client.calls == [
        ("mutate_account_deletion_resource_fenced", {
            "p_request_id": str(JOB.request_id), "p_lease_token": str(JOB.lease_token),
            "p_user_id": str(USER_ID), "p_resource_key": "profile",
            "p_expected_count": 1, "p_disposition": "delete",
        }),
        ("mutate_account_deletion_resource_fenced", {
            "p_request_id": str(JOB.request_id), "p_lease_token": str(JOB.lease_token),
            "p_user_id": str(USER_ID), "p_resource_key": "profile",
            "p_expected_count": 2, "p_disposition": "anonymize",
        }),
    ]


@pytest.mark.asyncio
async def test_adapter_verify_requires_a_boolean_result():
    client = RpcFake([True])
    adapter = SupabaseDeletionResourceAdapter(client=client, resource_key="profile")
    inventory = ResourceInventory("profile", 0, "delete")
    assert await adapter.verify(USER_ID, inventory) is True

    bad = SupabaseDeletionResourceAdapter(client=RpcFake([1]), resource_key="profile")
    with pytest.raises(TypeError):
        await bad.verify(USER_ID, inventory)


def test_adapter_factory_registers_every_and_only_manifest_resource():
    adapters = build_supabase_deletion_adapters(RpcFake([]))
    assert {adapter.resource_key for adapter in adapters} == USER_DELETION_REQUIRED_RESOURCES
    assert len(adapters) == len(USER_DELETION_REQUIRED_RESOURCES)
    assert tuple(adapter.resource_key for adapter in adapters) == USER_DELETION_RESOURCE_ORDER
