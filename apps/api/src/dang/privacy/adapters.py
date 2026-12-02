from __future__ import annotations

from uuid import UUID

from dang.integrations.supabase_rest import SupabaseRestClient
from dang.privacy.queue import AccountDeletionJob
from dang.privacy.worker import ResourceInventory


class SupabaseDeletionResourceAdapter:
    """A manifest-pinned resource adapter backed by service-role SQL RPCs."""

    def __init__(self, *, client: SupabaseRestClient, resource_key: str) -> None:
        self._client = client
        self.resource_key = resource_key

    async def inventory(self, user_id: UUID) -> ResourceInventory:
        payload = await self._client.rpc(
            "inventory_account_deletion_resource",
            {"p_user_id": str(user_id), "p_resource_key": self.resource_key},
        )
        if not isinstance(payload, dict) or payload.get("resource_key") != self.resource_key:
            raise TypeError("Supabase returned an invalid deletion resource inventory")
        count = payload.get("record_count")
        disposition = payload.get("disposition")
        retention_basis = payload.get("retention_basis")
        block_reason = payload.get("block_reason")
        if (
            isinstance(count, bool)
            or not isinstance(count, int)
            or count < 0
            or disposition not in {"delete", "anonymize", "retain", "block"}
            or (retention_basis is not None and not isinstance(retention_basis, str))
            or (block_reason is not None and not isinstance(block_reason, str))
        ):
            raise TypeError("Supabase returned an invalid deletion resource inventory")
        return ResourceInventory(
            resource_key=self.resource_key,
            record_count=count,
            disposition=disposition,
            retention_basis=retention_basis,
            block_reason=block_reason,
        )

    async def _mutate(self, job: AccountDeletionJob, expected_count: int, disposition: str) -> int:
        result = await self._client.rpc(
            "mutate_account_deletion_resource_fenced",
            {
                "p_request_id": str(job.request_id),
                "p_lease_token": str(job.lease_token),
                "p_user_id": str(job.user_id),
                "p_resource_key": self.resource_key,
                "p_expected_count": expected_count,
                "p_disposition": disposition,
            },
        )
        if isinstance(result, bool) or not isinstance(result, int) or result < 0:
            raise TypeError("Supabase returned an invalid deletion resource affected count")
        return result

    async def delete(self, job: AccountDeletionJob, expected_count: int) -> int:
        return await self._mutate(job, expected_count, "delete")

    async def anonymize(self, job: AccountDeletionJob, expected_count: int) -> int:
        return await self._mutate(job, expected_count, "anonymize")

    async def verify(self, user_id: UUID, inventory: ResourceInventory) -> bool:
        if inventory.resource_key != self.resource_key:
            raise ValueError("Deletion inventory does not belong to this resource adapter")
        result = await self._client.rpc(
            "verify_account_deletion_resource",
            {"p_user_id": str(user_id), "p_resource_key": self.resource_key},
        )
        if not isinstance(result, bool):
            raise TypeError("Supabase returned an invalid deletion resource verification")
        return result


def build_supabase_deletion_adapters(
    client: SupabaseRestClient,
) -> tuple[SupabaseDeletionResourceAdapter, ...]:
    from dang.privacy.manifest import USER_DELETION_RESOURCE_ORDER

    return tuple(
        SupabaseDeletionResourceAdapter(client=client, resource_key=key)
        for key in USER_DELETION_RESOURCE_ORDER
    )
