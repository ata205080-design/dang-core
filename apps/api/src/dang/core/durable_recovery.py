from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from dang.core.durable_resume import (
    DurableHarnessRestoration,
    DurableHarnessResumeCoordinator,
    DurableHarnessResumeError,
)
from dang.core.durable_step_journal import DurableStepIntent, DurableStepJournal, DurableStepPersistence
from dang.core.harness import HarnessSnapshot, HarnessState
from dang.planner.planner import ExecutionPlan
from dang.tools.contracts import ToolExecutionResult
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


class DurableHarnessAdmissionError(RuntimeError):
    def __init__(self, outcome: "DurableRecoveryOutcome", reason: str) -> None:
        self.outcome = outcome
        self.reason = reason
        super().__init__(reason)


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


class DurableHarnessExecutionSession:
    """Owns the acquired run lease and durable checkpoint/tool-step operations."""

    def __init__(
        self,
        *,
        run_coordinator: DurableRunCoordinator,
        step_journal: DurableStepJournal,
        resume_coordinator: DurableHarnessResumeCoordinator,
        record: DurableRunRecord,
        lease: RunLease,
        snapshot: HarnessSnapshot,
    ) -> None:
        self.run_coordinator = run_coordinator
        self.step_journal = step_journal
        self.resume_coordinator = resume_coordinator
        self.record = record
        self.lease = lease
        self.snapshot = snapshot
        self.closed = False

    async def renew(self) -> None:
        if self.closed or self.lease is None:
            raise RuntimeError("DURABLE_HARNESS_SESSION_NOT_ACTIVE")
        self.lease = await self.run_coordinator.renew_lease(self.record, self.lease)

    async def begin_tool_step(
        self,
        *,
        step_id: str,
        tool_id: str,
        tool_version: str,
        arguments: dict,
        idempotency_key: str,
        execution_target_ref: str | None,
    ) -> DurableStepIntent:
        if self.closed or self.lease is None:
            raise RuntimeError("DURABLE_HARNESS_SESSION_NOT_ACTIVE")
        await self.renew()
        return await self.step_journal.begin_tool_step(
            organization_id=self.record.organization_id,
            run_id=self.record.run_id,
            step_id=step_id,
            tool_id=tool_id,
            tool_version=tool_version,
            arguments=arguments,
            idempotency_key=idempotency_key,
            lease_token=self.lease.lease_token,
            execution_target_ref=execution_target_ref,
        )

    async def finish_tool_step(
        self,
        intent: DurableStepIntent,
        *,
        status: str,
        result: dict | None = None,
        external_execution_id: str | None = None,
        error_code: str | None = None,
    ) -> None:
        if self.closed or self.lease is None:
            raise RuntimeError("DURABLE_HARNESS_SESSION_NOT_ACTIVE")
        await self.step_journal.finish_tool_step(
            intent,
            lease_token=self.lease.lease_token,
            status=status,
            result=result,
            external_execution_id=external_execution_id,
            error_code=error_code,
        )

    async def attach_external_execution(
        self, intent: DurableStepIntent, *, external_execution_id: str
    ) -> None:
        if self.closed or self.lease is None:
            raise RuntimeError("DURABLE_HARNESS_SESSION_NOT_ACTIVE")
        await self.step_journal.attach_external_execution(
            intent,
            lease_token=self.lease.lease_token,
            external_execution_id=external_execution_id,
        )

    async def save_checkpoint(
        self,
        *,
        plan: ExecutionPlan,
        completed_results: tuple[tuple[str, ToolExecutionResult], ...],
        current_step_id: str | None,
    ) -> None:
        if self.closed or self.lease is None:
            raise RuntimeError("DURABLE_HARNESS_SESSION_NOT_ACTIVE")
        self.snapshot = await self.resume_coordinator.save(
            self.snapshot,
            plan=plan,
            completed_results=completed_results,
            current_step_id=current_step_id,
            lease_token=self.lease.lease_token,
        )

    async def release(self) -> None:
        if self.closed or self.lease is None:
            return
        await self.run_coordinator.release_lease(self.record, self.lease)
        self.lease = None
        self.closed = True

    async def finish(self, *, status: str, error_code: str | None = None) -> None:
        if self.closed or self.lease is None:
            raise RuntimeError("DURABLE_HARNESS_SESSION_NOT_ACTIVE")
        self.lease = await self.run_coordinator.renew_lease(self.record, self.lease)
        await self.run_coordinator.finish_run(
            self.record,
            self.lease,
            status=status,
            error_code=error_code,
        )
        self.lease = None
        self.closed = True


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
        persistence: DurableStepPersistence,
    ) -> None:
        self._runs = run_coordinator
        self._recovery = recovery_coordinator
        self._resume = resume_coordinator
        self._persistence = persistence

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
            if start.record.status == "succeeded":
                try:
                    restoration = await self._restore_if_present(
                        organization_id=organization_id,
                        actor_id=actor_id,
                        request_id=request_id,
                        run_id=start.record.run_id,
                        actor_role=actor_role,
                        current_tools=current_tools,
                    )
                except DurableHarnessResumeError as exc:
                    return DurableHarnessRecoveryResult(
                        outcome=DurableRecoveryOutcome.MANUAL_REVIEW,
                        record=start.record,
                        reason=str(exc),
                    )
                if (
                    restoration is None
                    or not await self._resume_matches_journal(
                        organization_id=organization_id,
                        run_id=start.record.run_id,
                        restoration=restoration,
                    )
                    or not await self._terminal_plan_is_complete(
                        organization_id=organization_id,
                        run_id=start.record.run_id,
                        restoration=restoration,
                    )
                ):
                    return DurableHarnessRecoveryResult(
                        outcome=DurableRecoveryOutcome.MANUAL_REVIEW,
                        record=start.record,
                        reason="Terminal successful run has no aligned resume checkpoint",
                    )
                return DurableHarnessRecoveryResult(
                    outcome=DurableRecoveryOutcome.TERMINAL,
                    record=start.record,
                    restoration=restoration,
                    reason="Completed run can be re-synthesized without re-executing tools",
                )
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
                if restoration is not None and not await self._resume_matches_journal(
                    organization_id=organization_id,
                    run_id=start.record.run_id,
                    restoration=restoration,
                ):
                    await self._runs.release_lease(start.record, start.lease)
                    return DurableHarnessRecoveryResult(
                        outcome=DurableRecoveryOutcome.MANUAL_REVIEW,
                        record=start.record,
                        recovery_plan=plan,
                        reason="Checkpoint completed-step set does not match the durable tool journal",
                    )
                if restoration is not None and restoration.snapshot.state not in {
                    HarnessState.PLANNING,
                    HarnessState.RUNNING,
                }:
                    await self._runs.release_lease(start.record, start.lease)
                    return DurableHarnessRecoveryResult(
                        outcome=DurableRecoveryOutcome.WAITING,
                        record=start.record,
                        recovery_plan=plan,
                        reason="Harness checkpoint is paused or waiting for an explicit decision",
                    )
                    await self._runs.release_lease(start.record, start.lease)
                    return DurableHarnessRecoveryResult(
                        outcome=DurableRecoveryOutcome.MANUAL_REVIEW,
                        record=start.record,
                        recovery_plan=plan,
                        reason="Checkpoint completed-step set does not match the durable tool journal",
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
                if (
                    restoration is None
                    or not await self._resume_matches_journal(
                        organization_id=organization_id,
                        run_id=start.record.run_id,
                        restoration=restoration,
                    )
                ):
                    await self._runs.release_lease(start.record, start.lease)
                    return DurableHarnessRecoveryResult(
                        outcome=DurableRecoveryOutcome.MANUAL_REVIEW,
                        record=start.record,
                        recovery_plan=plan,
                        reason="Persisted execution steps have no valid resume envelope",
                    )
                if restoration.snapshot.state not in {
                    HarnessState.PLANNING,
                    HarnessState.RUNNING,
                }:
                    await self._runs.release_lease(start.record, start.lease)
                    return DurableHarnessRecoveryResult(
                        outcome=DurableRecoveryOutcome.WAITING,
                        record=start.record,
                        recovery_plan=plan,
                        reason="Harness checkpoint is paused or waiting for an explicit decision",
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

    async def _resume_matches_journal(
        self,
        *,
        organization_id: UUID,
        run_id: UUID,
        restoration: DurableHarnessRestoration,
    ) -> bool:
        """Reject checkpoints that omit or invent successful journaled tool steps."""
        state = await self._persistence.get_run_resume_state(
            organization_id=organization_id,
            run_id=run_id,
        )
        if not isinstance(state, dict) or state.get("run_id") != str(run_id):
            return False
        steps = state.get("steps")
        if not isinstance(steps, list):
            return False
        journal_completed: set[str] = set()
        for step in steps:
            if not isinstance(step, dict) or step.get("step_type") != "harness.tool_intent.v1":
                continue
            if step.get("status") == "skipped":
                continue
            if step.get("status") != "succeeded":
                return False
            input_snapshot = step.get("input_snapshot")
            step_id = input_snapshot.get("step_id") if isinstance(input_snapshot, dict) else None
            if not isinstance(step_id, str) or not step_id or step_id in journal_completed:
                return False
            journal_completed.add(step_id)
        checkpoint_completed = set(restoration.completed_results)
        return journal_completed == checkpoint_completed

    async def _terminal_plan_is_complete(
        self,
        *,
        organization_id: UUID,
        run_id: UUID,
        restoration: DurableHarnessRestoration,
    ) -> bool:
        state = await self._persistence.get_run_resume_state(
            organization_id=organization_id,
            run_id=run_id,
        )
        if not isinstance(state, dict) or state.get("run_id") != str(run_id):
            return False
        steps = state.get("steps")
        if not isinstance(steps, list):
            return False
        resolved: set[str] = set()
        for step in steps:
            if (
                not isinstance(step, dict)
                or step.get("step_type") != "harness.tool_intent.v1"
            ):
                continue
            status = step.get("status")
            if status not in {"succeeded", "skipped"}:
                return False
            input_snapshot = step.get("input_snapshot")
            step_id = input_snapshot.get("step_id") if isinstance(input_snapshot, dict) else None
            if not isinstance(step_id, str) or not step_id or step_id in resolved:
                return False
            resolved.add(step_id)
        expected = {
            step.step_id
            for step in restoration.plan.steps
            if step.kind != "respond"
        }
        return resolved == expected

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
