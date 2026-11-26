from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from dang.tools.recovery_worker import RecoveryWorker, RecoveryWorkerResult


@dataclass(frozen=True)
class RecoveryCandidate:
    organization_id: UUID
    run_id: UUID


class RecoveryCandidateSource(Protocol):
    async def list_candidates(self, *, limit: int) -> list[RecoveryCandidate]: ...


@dataclass(frozen=True)
class RecoveryBatchItem:
    candidate: RecoveryCandidate
    result: RecoveryWorkerResult | None = None
    error: str | None = None


@dataclass(frozen=True)
class RecoveryBatchResult:
    discovered: int
    processed: int
    items: tuple[RecoveryBatchItem, ...]


class RecoveryBatchRunner:
    """Runs one bounded recovery batch; an external scheduler controls invocation cadence."""

    def __init__(
        self,
        *,
        source: RecoveryCandidateSource,
        worker: RecoveryWorker,
        max_concurrency: int = 4,
        batch_limit: int = 25,
    ) -> None:
        if not 1 <= max_concurrency <= 32:
            raise ValueError("Recovery concurrency must be between 1 and 32")
        if not 1 <= batch_limit <= 100:
            raise ValueError("Recovery batch limit must be between 1 and 100")
        self._source = source
        self._worker = worker
        self._max_concurrency = max_concurrency
        self._batch_limit = batch_limit

    async def run_batch(self) -> RecoveryBatchResult:
        candidates = await self._source.list_candidates(limit=self._batch_limit)
        if len(candidates) > self._batch_limit:
            raise ValueError("Candidate source exceeded the requested batch limit")

        seen: set[tuple[UUID, UUID]] = set()
        for candidate in candidates:
            key = (candidate.organization_id, candidate.run_id)
            if key in seen:
                raise ValueError("Candidate source returned a duplicate run")
            seen.add(key)

        semaphore = asyncio.Semaphore(self._max_concurrency)

        async def process(candidate: RecoveryCandidate) -> RecoveryBatchItem:
            async with semaphore:
                try:
                    result = await self._worker.run_once(
                        organization_id=candidate.organization_id,
                        run_id=candidate.run_id,
                    )
                except Exception as exc:
                    return RecoveryBatchItem(
                        candidate=candidate,
                        error=f"{type(exc).__name__}: recovery attempt failed",
                    )
                return RecoveryBatchItem(candidate=candidate, result=result)

        items = await asyncio.gather(*(process(item) for item in candidates))
        return RecoveryBatchResult(
            discovered=len(candidates),
            processed=len(items),
            items=tuple(items),
        )
