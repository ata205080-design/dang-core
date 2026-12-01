from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from dang.integrations.supabase_rest import SupabaseRestClient


@dataclass(frozen=True)
class AccountDeletionJob:
    request_id: UUID
    user_id: UUID
    lease_token: UUID
    lease_expires_at: datetime
    attempt_count: int


class SupabaseAccountDeletionQueue:
    """Trusted worker adapter for account-deletion lease RPCs.

    This adapter never deletes records. It only claims work, renews a lease,
    schedules a bounded retry, and lists jobs requiring operator review.
    """

    def __init__(self, client: SupabaseRestClient) -> None:
        self._client = client

    @staticmethod
    def _parse_jobs(payload: Any) -> list[AccountDeletionJob]:
        if not isinstance(payload, list) or any(not isinstance(row, dict) for row in payload):
            raise ValueError("Supabase returned an invalid account deletion claim")
        jobs: list[AccountDeletionJob] = []
        for row in payload:
            try:
                request_id = UUID(str(row["request_id"]))
                user_id = UUID(str(row["user_id"]))
                lease_token = UUID(str(row["lease_token"]))
                expires_raw = row["lease_expires_at"]
                expires_at = datetime.fromisoformat(str(expires_raw))
                attempt_count = row["attempt_count"]
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError("Supabase returned an incomplete account deletion claim") from exc
            if (
                request_id.int == 0
                or user_id.int == 0
                or lease_token.int == 0
                or expires_at.tzinfo is None
                or expires_at.utcoffset() is None
                or isinstance(attempt_count, bool)
                or not isinstance(attempt_count, int)
                or not 1 <= attempt_count <= 5
            ):
                raise ValueError("Supabase returned an invalid account deletion claim")
            jobs.append(AccountDeletionJob(request_id, user_id, lease_token, expires_at, attempt_count))
        return jobs

    async def preflight(self, user_id: UUID) -> tuple[str, ...]:
        result = await self._client.rpc(
            "inspect_account_deletion_preconditions", {"p_user_id": str(user_id)}
        )
        if not isinstance(result, dict):
            raise TypeError("Supabase returned an invalid account deletion preflight")
        can_finalize = result.get("can_finalize")
        blockers = result.get("blockers")
        if not isinstance(can_finalize, bool) or not isinstance(blockers, list):
            raise TypeError("Supabase returned an invalid account deletion preflight")
        codes: list[str] = []
        for blocker in blockers:
            if not isinstance(blocker, dict):
                raise TypeError("Supabase returned an invalid account deletion blocker")
            code, count = blocker.get("code"), blocker.get("count")
            if (
                not isinstance(code, str)
                or not code.isascii()
                or not code.isupper()
                or not code.replace("_", "").isalnum()
                or isinstance(count, bool)
                or not isinstance(count, int)
                or count < 1
            ):
                raise TypeError("Supabase returned an invalid account deletion blocker")
            codes.append(code)
        if can_finalize != (not codes):
            raise TypeError("Supabase returned an inconsistent account deletion preflight")
        return tuple(codes)

    async def recover_finalized(self) -> int:
        result = await self._client.rpc("recover_account_deletion_finalization", {})
        if isinstance(result, bool) or not isinstance(result, int) or result < 0:
            raise TypeError("Supabase returned an invalid account deletion recovery count")
        return result

    async def begin_finalization(self, *, request_id: UUID, lease_token: UUID) -> bool:
        result = await self._client.rpc(
            "begin_account_deletion_finalization",
            {"p_request_id": str(request_id), "p_lease_token": str(lease_token)},
        )
        if not isinstance(result, bool):
            raise TypeError("Supabase returned an invalid account deletion finalization result")
        return result

    async def complete_finalization(self, *, request_id: UUID, lease_token: UUID) -> bool:
        result = await self._client.rpc(
            "complete_account_deletion_finalization",
            {"p_request_id": str(request_id), "p_lease_token": str(lease_token)},
        )
        if not isinstance(result, bool):
            raise TypeError("Supabase returned an invalid account deletion completion result")
        return result

    async def claim(self) -> AccountDeletionJob | None:
        payload = await self._client.rpc("claim_account_deletion_request", {})
        jobs = self._parse_jobs(payload)
        if len(jobs) > 1:
            raise ValueError("Supabase returned more account deletion claims than requested")
        return jobs[0] if jobs else None

    async def heartbeat(self, *, request_id: UUID, lease_token: UUID) -> datetime | None:
        result = await self._client.rpc(
            "renew_account_deletion_lease",
            {"p_request_id": str(request_id), "p_lease_token": str(lease_token)},
        )
        if result is None:
            return None
        if not isinstance(result, str):
            raise TypeError("Supabase returned an invalid account deletion lease expiry")
        try:
            expires_at = datetime.fromisoformat(result)
        except ValueError as exc:
            raise ValueError("Supabase returned an invalid account deletion lease expiry") from exc
        if expires_at.tzinfo is None or expires_at.utcoffset() is None:
            raise ValueError("Supabase returned a timezone-naive account deletion lease expiry")
        return expires_at

    async def retry(
        self,
        *,
        request_id: UUID,
        lease_token: UUID,
        error_code: str,
        retryable: bool,
    ) -> bool:
        if not isinstance(retryable, bool):
            raise TypeError("Retryable flag must be boolean")
        if not isinstance(error_code, str) or not re.fullmatch(r"[A-Z0-9_]{1,64}", error_code):
            raise ValueError("Error code must be a short uppercase identifier")
        result = await self._client.rpc(
            "retry_account_deletion_request",
            {
                "p_request_id": str(request_id),
                "p_lease_token": str(lease_token),
                "p_error_code": error_code,
                "p_retryable": retryable,
            },
        )
        if not isinstance(result, bool):
            raise TypeError("Supabase returned an invalid account deletion retry result")
        return result

    async def list_manual_review(self) -> list[dict[str, Any]]:
        result = await self._client.rpc("list_account_deletion_manual_review", {})
        if not isinstance(result, list) or any(not isinstance(row, dict) for row in result):
            raise ValueError("Supabase returned an invalid account deletion review queue")
        items: list[dict[str, Any]] = []
        for row in result:
            try:
                request_id = UUID(str(row["request_id"]))
                requested_at = datetime.fromisoformat(str(row["requested_at"]))
                attempts = row["attempt_count"]
                error_code = row["last_error_code"]
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError("Supabase returned an incomplete manual-review item") from exc
            if (
                request_id.int == 0
                or requested_at.tzinfo is None
                or requested_at.utcoffset() is None
                or isinstance(attempts, bool)
                or not isinstance(attempts, int)
                or attempts < 1
                or not isinstance(error_code, str)
                or not error_code
                or len(error_code) > 64
            ):
                raise ValueError("Supabase returned an invalid manual-review item")
            items.append({"request_id": request_id, "requested_at": requested_at, "attempt_count": attempts, "last_error_code": error_code})
        return items
