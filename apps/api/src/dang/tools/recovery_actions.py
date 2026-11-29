from __future__ import annotations

from typing import Any, Protocol

from dang.tools.recovery import ExecutionObserver, RecoveryAction, RecoveryPlan
from dang.tools.supabase_execution_persistence import (
    RunLease,
    RunLeaseOutcome,
    SupabaseExecutionPersistence,
)


class BusinessEffectVerifier(Protocol):
    async def verify_effect(
        self,
        *,
        organization_id: Any,
        run_id: Any,
        step: dict[str, Any],
        evidence_reference: str,
    ) -> bool: ...


class SupabaseRecoveryActionHandler:
    """Completes a recovered step only after an independent business-effect check."""

    def __init__(
        self,
        *,
        persistence: SupabaseExecutionPersistence,
        observer: ExecutionObserver,
        verifier: BusinessEffectVerifier,
    ) -> None:
        self._persistence = persistence
        self._observer = observer
        self._verifier = verifier

    async def handle(self, *, plan: RecoveryPlan, lease: RunLease) -> str:
        if plan.action != RecoveryAction.VERIFY_EXTERNAL_RESULT:
            return "deferred: this recovery action requires a separately authorized executor"
        if plan.organization_id is None or plan.next_step_index is None:
            return "deferred: tenant scope or step index is missing"
        if (
            lease.outcome != RunLeaseOutcome.ACQUIRED
            or lease.lease_token is None
            or lease.run_id != plan.run_id
        ):
            raise ValueError("A matching acquired run lease is required")
        state = await self._persistence.get_run_resume_state(
            organization_id=plan.organization_id, run_id=plan.run_id
        )
        if state is None:
            return "deferred: run is not present in the requested organization"
        steps = state.get("steps")
        if not isinstance(steps, list) or plan.next_step_index >= len(steps):
            return "deferred: persisted step is missing"
        step = steps[plan.next_step_index]
        if not isinstance(step, dict) or step.get("status") != "running":
            return "deferred: persisted step is no longer running"
        execution_id = step.get("external_execution_id")
        workflow_id = step.get("workflow_id")
        if (
            not isinstance(execution_id, str)
            or not execution_id.strip()
            or execution_id != plan.external_execution_id
            or not isinstance(workflow_id, str)
            or not workflow_id.strip()
        ):
            return "deferred: external execution reference does not match the persisted step"
        external = await self._observer.get_execution_state(
            workflow_id=workflow_id, execution_id=execution_id
        )
        expected_evidence_reference = (
            f"n8n://{workflow_id}/executions/{execution_id}"
        )
        if (
            external.status.lower() != "success"
            or not external.result_available
            or external.evidence_reference != expected_evidence_reference
        ):
            return "deferred: external execution has no complete, correctly scoped evidence"
        verified = await self._verifier.verify_effect(
            organization_id=plan.organization_id,
            run_id=plan.run_id,
            step=step,
            evidence_reference=external.evidence_reference,
        )
        if verified is not True:
            return "deferred: business effect was not independently verified"
        step_type = step.get("step_type")
        input_snapshot = step.get("input_snapshot")
        if not isinstance(step_type, str) or not step_type.strip():
            return "deferred: persisted step type is invalid"
        if not isinstance(input_snapshot, dict):
            return "deferred: persisted input snapshot is invalid"
        output_snapshot = step.get("output_snapshot")
        if not isinstance(output_snapshot, dict):
            output_snapshot = {}
        output_snapshot = {**output_snapshot, "recovery_verification": {
            "verified": True, "evidence_reference": external.evidence_reference
        }}
        saved = await self._persistence.record_run_step(
            organization_id=plan.organization_id,
            run_id=plan.run_id,
            step_index=plan.next_step_index,
            step_type=step_type,
            tool_key=step.get("tool_key"),
            workflow_id=workflow_id,
            status="succeeded",
            input_snapshot=input_snapshot,
            output_snapshot=output_snapshot,
            idempotency_key=step.get("idempotency_key"),
            external_execution_id=execution_id,
            lease_token=lease.lease_token,
        )
        if saved is not True:
            return "deferred: database did not confirm the fenced step transition"
        return "verified: business effect confirmed and step persisted as succeeded"
