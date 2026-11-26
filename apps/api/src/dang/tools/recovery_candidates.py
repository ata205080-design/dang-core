from __future__ import annotations

from typing import Any
from uuid import UUID

from dang.integrations.supabase_rest import SupabaseRestClient
from dang.tools.recovery_batch import RecoveryCandidate


class SupabaseRecoveryCandidateSource:
    """Lists only queued or running runs whose database lease is absent or expired."""

    def __init__(self, client: SupabaseRestClient) -> None:
        self._client = client

    async def list_candidates(self, *, limit: int) -> list[RecoveryCandidate]:
        if not 1 <= limit <= 100:
            raise ValueError("Recovery candidate limit must be between 1 and 100")

        payload: Any = await self._client.rpc(
            "list_recoverable_agent_runs",
            {"p_limit": limit},
        )
        if not isinstance(payload, list):
            raise TypeError("Recovery candidate RPC must return a list")
        if len(payload) > limit:
            raise ValueError("Recovery candidate RPC exceeded the requested limit")

        candidates: list[RecoveryCandidate] = []
        seen: set[tuple[UUID, UUID]] = set()
        for row in payload:
            if not isinstance(row, dict):
                raise TypeError("Recovery candidate row must be an object")
            try:
                candidate = RecoveryCandidate(
                    organization_id=UUID(str(row["organization_id"])),
                    run_id=UUID(str(row["run_id"])),
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError("Recovery candidate row has invalid identifiers") from exc

            key = (candidate.organization_id, candidate.run_id)
            if key in seen:
                raise ValueError("Recovery candidate RPC returned a duplicate run")
            seen.add(key)
            candidates.append(candidate)

        return candidates
