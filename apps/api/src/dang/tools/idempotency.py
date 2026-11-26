from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class IdempotencyRecord:
    fingerprint: str
    status: str
    response: dict | None = None


class IdempotencyStore(Protocol):
    async def get(self, key: str) -> IdempotencyRecord | None: ...
    async def reserve(self, key: str, fingerprint: str) -> bool: ...
    async def complete(self, key: str, response: dict) -> None: ...


class InMemoryIdempotencyStore:
    """Single-process test adapter only; production requires atomic shared storage."""

    def __init__(self) -> None:
        self._records: dict[str, IdempotencyRecord] = {}

    async def get(self, key: str) -> IdempotencyRecord | None:
        return self._records.get(key)

    async def reserve(self, key: str, fingerprint: str) -> bool:
        if key in self._records:
            return False
        self._records[key] = IdempotencyRecord(fingerprint=fingerprint, status="reserved")
        return True

    async def complete(self, key: str, response: dict) -> None:
        record = self._records[key]
        self._records[key] = IdempotencyRecord(record.fingerprint, "completed", response)
