from __future__ import annotations

from typing import Protocol
from uuid import UUID

from dang.privacy.queue import AccountDeletionJob, SupabaseAccountDeletionQueue
from dang.privacy.worker import DeletionLeaseLost, ResourceOutcome


class AuthAdminClient(Protocol):
    async def delete_auth_user(self, user_id: UUID) -> None: ...


class SupabaseAccountDeletionFinalizer:
    """Two-phase, idempotent Auth identity finalizer.

    The database marker is written under the active worker lease before the
    Auth Admin delete. The request completion RPC is deliberately called by
    the executor only after this method returns, leaving a recoverable window
    if the process dies after Auth deletion.
    """

    def __init__(
        self, *, queue: SupabaseAccountDeletionQueue, auth_admin: AuthAdminClient
    ) -> None:
        self._queue = queue
        self._auth_admin = auth_admin

    async def finalize(
        self, job: AccountDeletionJob, outcomes: tuple[ResourceOutcome, ...]
    ) -> None:
        if not outcomes or any(outcome.verified is not True for outcome in outcomes):
            raise ValueError("All deletion resources must verify before Auth finalization")
        started = await self._queue.begin_finalization(
            request_id=job.request_id, lease_token=job.lease_token
        )
        if started is not True:
            raise DeletionLeaseLost("Account deletion finalization lease is no longer valid")
        await self._auth_admin.delete_auth_user(job.user_id)
