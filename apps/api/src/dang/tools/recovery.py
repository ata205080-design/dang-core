from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol
from uuid import UUID

from dang.tools.supabase_execution_persistence import SupabaseExecutionPersistence


class RecoveryAction(StrEnum):
    NO_STEPS = "no_steps"
    CONTINUE_AFTER_COMPLETED = "continue_after_completed"
    START_PENDING_STEP = "start_pending_step"
    WAIT_FOR_APPROVAL = "wait_for_approval"
    WAIT_FOR_EXTERNAL_EXECUTION = "wait_for_external_execution"
    VERIFY_EXTERNAL_RESULT = "verify_external_result"
    RETRY_REQUIRES_ATOMIC_CLAIM = "retry_requires_atomic_claim"
    MANUAL_REVIEW = "manual_review"
    BLOCKED_INVALID_STATE = "blocked_invalid_state"


@dataclass(frozen=True)
class ExternalExecutionState:
    status: str
    result_available: bool = False
    evidence_reference: str | None = None


class ExecutionObserver(Protocol):
    async def get_execution_state(
        self, *, execution_target_ref: str, execution_id: str
    ) -> ExternalExecutionState: ...


@dataclass(frozen=True)
class RecoveryPlan:
    run_id: UUID
    action: RecoveryAction
    next_step_index: int | None = None
    external_execution_id: str | None = None
    reason: str = ""
    organization_id: UUID | None = None


class RunRecoveryCoordinator:
    """Read-only recovery planner; it never dispatches or retries external actions."""

    def __init__(
        self,
        *,
        persistence: SupabaseExecutionPersistence,
        observer: ExecutionObserver,
    ) -> None:
        self._persistence = persistence
        self._observer = observer

    async def inspect(
        self, *, organization_id: UUID, run_id: UUID
    ) -> RecoveryPlan:
        state = await self._persistence.get_run_resume_state(
            organization_id=organization_id,
            run_id=run_id,
        )
        if state is None:
            return RecoveryPlan(
                run_id=run_id,
                action=RecoveryAction.BLOCKED_INVALID_STATE,
                reason="Run was not found in the requested organization",
            )

        steps: list[dict[str, Any]] = state["steps"]
        if not steps:
            return RecoveryPlan(
                run_id=run_id,
                action=RecoveryAction.NO_STEPS,
                reason="No persisted steps exist; reconstruct the plan before execution",
            )

        executable_steps = [
            step for step in steps
            if step.get("step_type") != "harness.checkpoint.v1"
        ]
        if not executable_steps:
            return RecoveryPlan(
                run_id=run_id,
                action=RecoveryAction.NO_STEPS,
                reason=(
                    "Only Harness checkpoint metadata exists; restore and reconstruct "
                    "the executable plan before dispatch"
                ),
                organization_id=organization_id,
            )

        for step in steps:
            # Harness snapshots share the existing append-only run-step table,
            # but are metadata records, never executable plan steps.
            if step.get("step_type") == "harness.checkpoint.v1":
                continue
            index = step["step_index"]
            status = step.get("status")

            if status in {"succeeded", "skipped"}:
                continue

            if status == "awaiting_approval":
                return RecoveryPlan(
                    run_id=run_id,
                    action=RecoveryAction.WAIT_FOR_APPROVAL,
                    next_step_index=index,
                    reason="A human approval decision is required before continuing",
                )

            if status == "pending":
                return RecoveryPlan(
                    run_id=run_id,
                    action=RecoveryAction.START_PENDING_STEP,
                    next_step_index=index,
                    reason="The next step is pending and has no recorded execution attempt",
                )

            if status == "running":
                execution_id = step.get("external_execution_id")
                execution_target_ref = step.get("execution_target_ref")
                if not execution_id or not execution_target_ref:
                    return RecoveryPlan(
                        run_id=run_id,
                        action=RecoveryAction.MANUAL_REVIEW,
                        next_step_index=index,
                        reason=(
                            "The step is marked running but has no external execution "
                            "reference; dispatch outcome is ambiguous"
                        ),
                    )

                external = await self._observer.get_execution_state(
                    execution_target_ref=execution_target_ref,
                    execution_id=execution_id,
                )
                normalized = external.status.lower()
                if normalized in {"new", "running", "waiting"}:
                    return RecoveryPlan(
                        run_id=run_id,
                        action=RecoveryAction.WAIT_FOR_EXTERNAL_EXECUTION,
                        next_step_index=index,
                        external_execution_id=execution_id,
                        reason="The original external execution is still active",
                    )
                if normalized == "success":
                    if not external.result_available or not external.evidence_reference:
                        return RecoveryPlan(
                            run_id=run_id,
                            action=RecoveryAction.MANUAL_REVIEW,
                            next_step_index=index,
                            external_execution_id=execution_id,
                            reason=(
                                "The provider reports success but no verifiable result evidence "
                                "is available"
                            ),
                        )
                    return RecoveryPlan(
                        run_id=run_id,
                        action=RecoveryAction.VERIFY_EXTERNAL_RESULT,
                        next_step_index=index,
                        external_execution_id=execution_id,
                        reason=(
                            "The original execution completed; verify its evidence "
                            "before marking the step successful"
                        ),
                    )
                return RecoveryPlan(
                    run_id=run_id,
                    action=RecoveryAction.MANUAL_REVIEW,
                    next_step_index=index,
                    external_execution_id=execution_id,
                    reason=(
                        f"The original external execution ended with status "
                        f"{normalized!r}; automatic replay is disabled"
                    ),
                )

            if status == "failed":
                if step.get("external_execution_id"):
                    return RecoveryPlan(
                        run_id=run_id,
                        action=RecoveryAction.MANUAL_REVIEW,
                        next_step_index=index,
                        external_execution_id=step["external_execution_id"],
                        reason="An external attempt exists; inspect it before any retry",
                    )
                if step.get("idempotency_key"):
                    return RecoveryPlan(
                        run_id=run_id,
                        action=RecoveryAction.RETRY_REQUIRES_ATOMIC_CLAIM,
                        next_step_index=index,
                        reason=(
                            "A stable idempotency key exists, but retry requires an "
                            "fresh atomic run lease claim and provider idempotency verification; "
                            "this read-only planner does not dispatch"
                        ),
                    )
                return RecoveryPlan(
                    run_id=run_id,
                    action=RecoveryAction.MANUAL_REVIEW,
                    next_step_index=index,
                    reason="Failed step has no idempotency key; safe retry cannot be proven",
                )

            return RecoveryPlan(
                run_id=run_id,
                action=RecoveryAction.BLOCKED_INVALID_STATE,
                next_step_index=index,
                reason=f"Unsupported persisted step status: {status!r}",
            )

        return RecoveryPlan(
            run_id=run_id,
            action=RecoveryAction.CONTINUE_AFTER_COMPLETED,
            next_step_index=len(steps),
            reason="All persisted steps are complete; continue with the next planned step",
        )
