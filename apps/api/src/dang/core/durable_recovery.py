from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from dang.core.durable_resume import (
    DurableHarnessRestoration,
    DurableHarnessResumeCoordinator,
    DurableHarnessResumeError,
)
from dang.core.durable_run import (
    DurableRunCoordinator,
    DurableRunRecord,
    DurableRunStart,
)
from dang.tools.recovery import (
    RecoveryAction,
    RecoveryPlan,
    RunRecoveryCoordinator,
)
from dang.tools.supabase_execution_persistence import RunLease


class DurableRecoveryOutcome(StrEnum):
    PLAN_REQUIRED = "plan_required"
    RESUMABLE = "resumable"
    BUSY = "busy"
    TERMINAL = "terminal"
    NOT_CLAIMABLE = "not_claimable"
    WAITING = "waiting"
    MANUAL_REVIEW = "manual_review"


@dataclass(frozen=True)
class DurableHarnessRecoveryResult:
    outcome: DurableRecoveryOutcome
    record: DurableRunRecord | None = None
    lease: RunLease | None = None
    recovery_plan: RecoveryPlan | None = None
    restoration: DurableHarnessRestoration | None = None
    reason: str = ""


_WAIT_ACTIONS = frozenset({
    RecoveryAction.WAIT_FOR_APPROVAL,
    RecoveryAction.WAIT_FOR_EXTERNAL_EXECUTION,
})
_MANUAL_ACTIONS = frozenset({
    RecoveryAction.MANUAL_REVIEW,
    RecoveryAction.VERIFY_EXTERNAL_RESULT,
    RecoveryAction.RETRY_REQUIRES_ATOMIC_CLAIM,
    RecoveryAction.BLOCKED_INVALID_STATE,
})


class DurableHarnessRecoveryHandler:
    """Acquire a run fence, inspect persisted effects, and restore only safe state.

    The handler is admission/recovery coordination only. It never dispatches or
    retries a tool. Ambiguous external effects and unverified evidence are sent
    to manual review; waiting states release the lease for later resumption.
    """

    def __init__(
        self,
        *,
        run_coordinator: DurableRunCoordinator,
        recovery_coordinator: RunRecoveryCoordinator,
        resume_coordinator: DurableHarnessResumeCoordinator,
    ) -> None:
        self._runs = run_coordinator
        self._recovery = recovery_coordinator
        self._resume = resume_coordinator

    async def prepare(
        self,
        *,
        organization_id: UUID,
        actor_id: UUID,
        request_id: UUID,
        user_request: str,
        language: str,
        data_classification: str = "internal",
        knowledge_context: str = "",
        conversation_context: str = "",
        actor_role: str,
        current_tools: list,
    ) -> DurableHarnessRecoveryResult:
        start: DurableRunStart = await self._runs.begin(
            organization_id=organization_id,
            actor_id=actor_id,
            request_id=request_id,
            user_request=user_request,
            language=language,
            data_classification=data_classification,
            knowledge_context=knowledge_context,
            conversation_context=conversation_context,
        )
        if start.outcome == "busy":
            return DurableHarnessRecoveryResult(
                outcome=DurableRecoveryOutcome.BUSY,
                record=start.record,
                reason="Another worker owns the active run lease",
            )
        if start.outcome == "terminal":
            return DurableHarnessRecoveryResult(
                outcome=DurableRecoveryOutcome.TERMINAL,
                record=start.record,
                reason="The durable Agent run is already terminal",
            )
        if start.outcome != "acquired" or start.lease is None:
            return DurableHarnessRecoveryResult(
                outcome=DurableRecoveryOutcome.NOT_CLAIMABLE,
                record=start.record,
                reason="The durable Agent run is not currently claimable",
            )

        try:
            plan = await self._recovery.inspect(
                organization_id=organization_id,
                run_id=start.record.run_id,
            )
            if plan.action == RecoveryAction.NO_STEPS:
                restoration = await self._restore_if_present(
                    organization_id=organization_id,
                    actor_id=actor_id,
                    request_id=request_id,
                    run_id=start.record.run_id,
                    actor_role=actor_role,
                    current_tools=current_tools,
                )
                return DurableHarnessRecoveryResult(
                    outcome=(
                        DurableRecoveryOutcome.RESUMABLE
                        if restoration is not None
                        else DurableRecoveryOutcome.PLAN_REQUIRED
                    ),
                    record=start.record,
                    lease=start.lease,
                    recovery_plan=plan,
                    restoration=restoration,
                    reason=(
                        "Restore the validated plan and completed results"
                        if restoration is not None
                        else "No checkpoint exists; a fresh plan is required"
                    ),
                )

            if plan.action in {
                RecoveryAction.CONTINUE_AFTER_COMPLETED,
                RecoveryAction.START_PENDING_STEP,
            }:
                restoration = await self._restore_if_present(
                    organization_id=organization_id,
                    actor_id=actor_id,
                    request_id=request_id,
                    run_id=start.record.run_id,
                    actor_role=actor_role,
                    current_tools=current_tools,
                )
                if restoration is None:
                    await self._runs.release_lease(start.record, start.lease)
                    return DurableHarnessRecoveryResult(
                        outcome=DurableRecoveryOutcome.MANUAL_REVIEW,
                        record=start.record,
                        recovery_plan=plan,
                        reason="Persisted execution steps have no valid resume envelope",
                    )
                return DurableHarnessRecoveryResult(
                    outcome=DurableRecoveryOutcome.RESUMABLE,
                    record=start.record,
                    lease=start.lease,
                    recovery_plan=plan,
                    restoration=restoration,
                    reason="Persisted effects and resume envelope are safe to continue",
                )

            if plan.action in _WAIT_ACTIONS:
                await self._runs.release_lease(start.record, start.lease)
                return DurableHarnessRecoveryResult(
                    outcome=DurableRecoveryOutcome.WAITING,
                    record=start.record,
                    recovery_plan=plan,
                    reason=plan.reason,
                )

            if plan.action in _MANUAL_ACTIONS:
                await self._runs.release_lease(start.record, start.lease)
                return DurableHarnessRecoveryResult(
                    outcome=DurableRecoveryOutcome.MANUAL_REVIEW,
                    record=start.record,
                    recovery_plan=plan,
                    reason=plan.reason,
                )

            await self._runs.release_lease(start.record, start.lease)
            return DurableHarnessRecoveryResult(
                outcome=DurableRecoveryOutcome.MANUAL_REVIEW,
                record=start.record,
                recovery_plan=plan,
                reason="Recovery planner returned an unsupported action",
            )
        except DurableHarnessResumeError as exc:
            await self._runs.release_lease(start.record, start.lease)
            return DurableHarnessRecoveryResult(
                outcome=DurableRecoveryOutcome.MANUAL_REVIEW,
                record=start.record,
                reason=str(exc),
            )
        except Exception:
            # Do not strand a lease when read/restore work fails. If release also
            # fails, the coordinator surfaces that failure rather than hiding it.
            await self._runs.release_lease(start.record, start.lease)
            raise

    async def _restore_if_present(
        self,
        *,
        organization_id: UUID,
        actor_id: UUID,
        request_id: UUID,
        run_id: UUID,
        actor_role: str,
        current_tools: list,
    ) -> DurableHarnessRestoration | None:
        return await self._resume.restore(
            organization_id=organization_id,
            actor_id=actor_id,
            request_id=request_id,
            run_id=run_id,
            actor_role=actor_role,
            current_tools=current_tools,
        )
