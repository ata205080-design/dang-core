from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol
from uuid import UUID

from dang.privacy.manifest import USER_DELETION_REQUIRED_RESOURCES, USER_DELETION_RESOURCE_ORDER
from dang.privacy.queue import AccountDeletionJob

Disposition = Literal["delete", "anonymize", "retain", "block"]


class DeletionSafetyError(RuntimeError):
    """A deletion operation was stopped because a safety invariant failed."""


class DeletionLeaseLost(DeletionSafetyError):
    """The worker no longer owns the request lease."""


@dataclass(frozen=True)
class ResourceInventory:
    resource_key: str
    record_count: int
    disposition: Disposition
    retention_basis: str | None = None
    block_reason: str | None = None

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,63}", self.resource_key):
            raise ValueError("Resource key must be a stable lowercase identifier")
        if isinstance(self.record_count, bool) or not isinstance(self.record_count, int) or self.record_count < 0:
            raise ValueError("Resource record count must be a non-negative integer")
        if self.disposition not in {"delete", "anonymize", "retain", "block"}:
            raise ValueError("Unsupported resource disposition")
        if self.disposition == "retain" and not (self.retention_basis and self.retention_basis.strip()):
            raise ValueError("Retained resources require a documented retention basis")
        if self.disposition != "retain" and self.retention_basis is not None:
            raise ValueError("Retention basis is only valid for retained resources")
        if self.disposition == "block" and not (self.block_reason and self.block_reason.strip()):
            raise ValueError("Blocked resources require a documented blocking reason")
        if self.disposition != "block" and self.block_reason is not None:
            raise ValueError("Blocking reason is only valid for blocked resources")


@dataclass(frozen=True)
class ResourceOutcome:
    resource_key: str
    disposition: Disposition
    inventoried: int
    affected: int
    verified: bool
    retention_basis: str | None = None


class DeletionResourceAdapter(Protocol):
    resource_key: str

    async def inventory(self, user_id: UUID) -> ResourceInventory: ...

    async def delete(self, job: AccountDeletionJob, expected_count: int) -> int: ...

    async def anonymize(self, job: AccountDeletionJob, expected_count: int) -> int: ...

    async def verify(self, user_id: UUID, inventory: ResourceInventory) -> bool: ...


class DeletionQueue(Protocol):
    async def preflight(self, user_id: UUID) -> tuple[str, ...]: ...

    async def recover_finalized(self) -> int: ...

    async def claim(self) -> AccountDeletionJob | None: ...

    async def complete_finalization(self, *, request_id: UUID, lease_token: UUID) -> bool: ...

    async def heartbeat(self, *, request_id: UUID, lease_token: UUID) -> Any: ...

    async def retry(
        self, *, request_id: UUID, lease_token: UUID, error_code: str, retryable: bool
    ) -> bool: ...


class DeletionFinalizer(Protocol):
    async def finalize(
        self, job: AccountDeletionJob, outcomes: tuple[ResourceOutcome, ...]
    ) -> None: ...


class AccountDeletionExecutor:
    """Inventory-first deletion orchestration; disabled unless explicitly enabled.

    The executor intentionally contains no table names or implicit delete queries.
    Every data domain must supply a reviewed adapter and the finalizer must provide
    an idempotent, recoverable terminal transition for the request and identity.
    """

    def __init__(
        self,
        *,
        queue: DeletionQueue,
        adapters: tuple[DeletionResourceAdapter, ...],
        required_resources: frozenset[str],
        finalizer: DeletionFinalizer,
        execution_enabled: bool = False,
        step_timeout_seconds: float = 240.0,
    ) -> None:
        if required_resources != USER_DELETION_REQUIRED_RESOURCES:
            raise ValueError("Required resources must exactly match the reviewed user-deletion manifest")
        if not 1 <= step_timeout_seconds <= 240:
            raise ValueError("Step timeout must be between 1 and 240 seconds")
        keys = [adapter.resource_key for adapter in adapters]
        if len(keys) != len(set(keys)):
            raise ValueError("Deletion resource adapters must have unique keys")
        missing = required_resources.difference(keys)
        unexpected = set(keys).difference(required_resources)
        if missing or unexpected:
            details = []
            if missing:
                details.append(f"missing={','.join(sorted(missing))}")
            if unexpected:
                details.append(f"unexpected={','.join(sorted(unexpected))}")
            raise ValueError(f"Deletion resource coverage is incomplete: {';'.join(details)}")
        if any(not re.fullmatch(r"[a-z][a-z0-9_]{1,63}", key) for key in keys):
            raise ValueError("Deletion adapter keys must be stable lowercase identifiers")
        self._queue = queue
        adapter_by_key = {adapter.resource_key: adapter for adapter in adapters}
        self._adapters = tuple(adapter_by_key[key] for key in USER_DELETION_RESOURCE_ORDER)
        self._finalizer = finalizer
        self._enabled = execution_enabled
        self._timeout = step_timeout_seconds

    async def _step(
        self, job: AccountDeletionJob, operation: Callable[[], Awaitable[Any]]
    ) -> Any:
        renewed = await self._queue.heartbeat(
            request_id=job.request_id, lease_token=job.lease_token
        )
        if renewed is None:
            raise DeletionLeaseLost("Deletion lease was lost before a resource step")
        result = await asyncio.wait_for(operation(), timeout=self._timeout)
        renewed = await self._queue.heartbeat(
            request_id=job.request_id, lease_token=job.lease_token
        )
        if renewed is None:
            raise DeletionLeaseLost("Deletion lease was lost after a resource step")
        return result

    async def build_inventory(self, job: AccountDeletionJob) -> tuple[ResourceInventory, ...]:
        inventory: list[ResourceInventory] = []
        for adapter in self._adapters:
            item = await self._step(job, lambda adapter=adapter: adapter.inventory(job.user_id))
            if not isinstance(item, ResourceInventory) or item.resource_key != adapter.resource_key:
                raise DeletionSafetyError("A resource adapter returned an invalid inventory")
            inventory.append(item)
        return tuple(inventory)

    async def process_one(self) -> tuple[ResourceOutcome, ...] | None:
        if not self._enabled:
            raise DeletionSafetyError("Account deletion execution is disabled")
        # Recover the crash window where Auth deletion committed but the
        # request's terminal status update did not.
        await self._queue.recover_finalized()
        job = await self._queue.claim()
        if job is None:
            return None
        try:
            return await self.execute(job)
        except DeletionLeaseLost:
            # A different worker owns the lease now; stale workers must not retry.
            raise
        except DeletionSafetyError:
            await self._queue.retry(
                request_id=job.request_id,
                lease_token=job.lease_token,
                error_code="SAFETY_CHECK_FAILED",
                retryable=False,
            )
            raise
        except TimeoutError:
            await self._queue.retry(
                request_id=job.request_id,
                lease_token=job.lease_token,
                error_code="RESOURCE_STEP_TIMEOUT",
                retryable=True,
            )
            raise
        except Exception:
            await self._queue.retry(
                request_id=job.request_id,
                lease_token=job.lease_token,
                error_code="RESOURCE_ADAPTER_ERROR",
                retryable=True,
            )
            raise

    async def execute(self, job: AccountDeletionJob) -> tuple[ResourceOutcome, ...]:
        if not self._enabled:
            raise DeletionSafetyError("Account deletion execution is disabled")

        preflight_blockers = await self._step(
            job, lambda: self._queue.preflight(job.user_id)
        )
        if preflight_blockers:
            codes = ",".join(preflight_blockers)
            raise DeletionSafetyError(f"Account deletion preflight blocked: {codes}")

        inventory = await self.build_inventory(job)
        blocked = tuple(item for item in inventory if item.disposition == "block")
        if blocked:
            # Complete inventory first, then stop before the first destructive step.
            # The queue routes this safety error to manual review.
            keys = ",".join(item.resource_key for item in blocked)
            raise DeletionSafetyError(f"Deletion blocked by required preconditions: {keys}")
        outcomes: list[ResourceOutcome] = []
        for adapter, item in zip(self._adapters, inventory, strict=True):
            affected = 0
            if item.record_count > 0 and item.disposition == "delete":
                affected = await self._step(
                    job, lambda adapter=adapter, item=item: adapter.delete(job, item.record_count)
                )
            elif item.record_count > 0 and item.disposition == "anonymize":
                affected = await self._step(
                    job, lambda adapter=adapter, item=item: adapter.anonymize(job, item.record_count)
                )
            if (
                isinstance(affected, bool)
                or not isinstance(affected, int)
                or affected < 0
                or affected > item.record_count
            ):
                raise DeletionSafetyError("A resource adapter returned an invalid affected count")
            verified = await self._step(job, lambda adapter=adapter, item=item: adapter.verify(job.user_id, item))
            if verified is not True:
                raise DeletionSafetyError(
                    f"Resource verification failed: {item.resource_key}"
                )
            outcomes.append(
                ResourceOutcome(
                    resource_key=item.resource_key,
                    disposition=item.disposition,
                    inventoried=item.record_count,
                    affected=affected,
                    verified=True,
                    retention_basis=item.retention_basis,
                )
            )

        result = tuple(outcomes)
        await self._step(job, lambda: self._finalizer.finalize(job, result))
        completed = await self._queue.complete_finalization(
            request_id=job.request_id, lease_token=job.lease_token
        )
        if completed is not True:
            # If Auth deletion already committed, the next process_one call
            # completes this request through recover_finalized().
            raise DeletionLeaseLost("Account deletion finalization could not be committed")
        return result
