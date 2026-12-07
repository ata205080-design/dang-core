from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from dang.core.harness import HarnessSnapshot, save_checkpoint
from dang.core.harness_persistence import (
    HarnessPersistenceError,
    SupabaseHarnessCheckpointStore,
)
from dang.core.resume_contract import (
    ResumeContractError,
    encode_resume_envelope,
    restore_resume_envelope,
)
from dang.planner.planner import ExecutionPlan
from dang.tools.contracts import ToolDefinition, ToolExecutionResult


class DurableHarnessResumeError(RuntimeError):
    """Raised when a durable Harness resume envelope cannot be saved or restored."""


@dataclass(frozen=True)
class DurableHarnessRestoration:
    snapshot: HarnessSnapshot
    plan: ExecutionPlan
    completed_results: dict[str, ToolExecutionResult]


class DurableHarnessResumeCoordinator:
    """Persist and restore a validated plan against the current authorized tool catalog."""

    def __init__(self, checkpoint_store: SupabaseHarnessCheckpointStore) -> None:
        self._checkpoint_store = checkpoint_store

    async def save(
        self,
        snapshot: HarnessSnapshot,
        *,
        plan: ExecutionPlan,
        completed_results: tuple[tuple[str, ToolExecutionResult], ...],
        current_step_id: str | None,
        lease_token: UUID,
    ) -> HarnessSnapshot:
        try:
            envelope = encode_resume_envelope(
                plan=plan,
                organization_id=snapshot.organization_id,
                actor_id=snapshot.actor_id,
                request_id=snapshot.request_id,
                completed_results=completed_results,
            )
            updated = save_checkpoint(
                snapshot,
                {"resume_envelope": envelope},
                expected_version=snapshot.version,
                current_step_id=current_step_id,
                plan_id=plan.plan_id,
            )
            await self._checkpoint_store.save(updated, lease_token=lease_token)
        except (ResumeContractError, HarnessPersistenceError, ValueError) as exc:
            raise DurableHarnessResumeError("DURABLE_HARNESS_CHECKPOINT_REJECTED") from exc
        return updated

    async def restore(
        self,
        *,
        organization_id: UUID,
        actor_id: UUID,
        request_id: UUID,
        run_id: UUID,
        actor_role: str,
        current_tools: tuple[ToolDefinition, ...] | list[ToolDefinition],
    ) -> DurableHarnessRestoration | None:
        try:
            snapshot = await self._checkpoint_store.load_latest(
                organization_id=organization_id,
                run_id=run_id,
            )
        except HarnessPersistenceError as exc:
            raise DurableHarnessResumeError("DURABLE_HARNESS_CHECKPOINT_INVALID") from exc
        if snapshot is None:
            return None
        if (
            snapshot.organization_id != organization_id
            or snapshot.actor_id != actor_id
            or snapshot.request_id != request_id
            or snapshot.run_id != run_id
        ):
            raise DurableHarnessResumeError("DURABLE_HARNESS_IDENTITY_MISMATCH")
        checkpoint = snapshot.checkpoint
        if not isinstance(checkpoint, dict) or set(checkpoint) != {"resume_envelope"}:
            raise DurableHarnessResumeError("DURABLE_HARNESS_RESUME_ENVELOPE_MISSING")
        try:
            plan, completed = restore_resume_envelope(
                checkpoint["resume_envelope"],
                current_tools=current_tools,
                organization_id=organization_id,
                actor_id=actor_id,
                request_id=request_id,
                actor_role=actor_role,
            )
        except ResumeContractError as exc:
            raise DurableHarnessResumeError("DURABLE_HARNESS_RESUME_REJECTED") from exc
        if snapshot.plan_id != plan.plan_id:
            raise DurableHarnessResumeError("DURABLE_HARNESS_PLAN_ID_MISMATCH")
        return DurableHarnessRestoration(
            snapshot=snapshot,
            plan=plan,
            completed_results=completed,
        )
