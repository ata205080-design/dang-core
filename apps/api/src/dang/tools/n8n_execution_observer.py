from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Protocol


ObservedStatus = Literal["running", "waiting", "succeeded", "failed", "uncertain"]


@dataclass(frozen=True)
class N8nExecutionObservation:
    workflow_id: str
    execution_id: str
    status: ObservedStatus
    terminal: bool
    evidence: str


class N8nExecutionReadClient(Protocol):
    """Read-only client contract. Implementations must use n8n's read endpoint only."""

    async def get_execution(
        self, *, workflow_id: str, execution_id: str
    ) -> dict[str, Any] | None: ...


class N8nExecutionObserver:
    """Conservatively classify one persisted n8n execution reference.

    This class never starts, retries, cancels, or mutates a workflow. The
    workflow ID and execution ID must come from a trusted persisted run step.
    """

    _STATUS_MAP: dict[str, tuple[ObservedStatus, bool, str]] = {
        "new": ("running", False, "n8n reports the execution as new"),
        "running": ("running", False, "n8n reports the execution as running"),
        "waiting": ("waiting", False, "n8n reports the execution as waiting"),
        "success": ("succeeded", True, "n8n reports successful completion"),
        "error": ("failed", True, "n8n reports execution error"),
        "crashed": ("failed", True, "n8n reports execution crash"),
        # Cancellation is not proof that external side effects did not occur.
        "canceled": ("uncertain", False, "n8n reports cancellation; side-effect outcome is not proven"),
        "unknown": ("uncertain", False, "n8n reports an unknown execution state"),
    }

    def __init__(self, client: N8nExecutionReadClient) -> None:
        self._client = client

    async def observe(
        self, *, workflow_id: str, execution_id: str
    ) -> N8nExecutionObservation:
        if not isinstance(workflow_id, str) or not workflow_id.strip():
            raise ValueError("A persisted workflow ID is required")
        if (
            not isinstance(execution_id, str)
            or not execution_id.isascii()
            or not execution_id.isdigit()
            or len(execution_id) > 32
        ):
            raise ValueError("A persisted numeric n8n execution ID is required")

        record = await self._client.get_execution(
            workflow_id=workflow_id,
            execution_id=execution_id,
        )
        if record is None:
            return N8nExecutionObservation(
                workflow_id=workflow_id,
                execution_id=execution_id,
                status="uncertain",
                terminal=False,
                evidence="n8n execution was not found; absence is not proof of non-execution",
            )
        if not isinstance(record, dict):
            raise TypeError("n8n execution read returned an invalid record")
        returned_id = str(record.get("id", ""))
        returned_workflow = record.get("workflowId")
        if returned_id != execution_id or returned_workflow != workflow_id:
            raise ValueError("n8n execution identity does not match the persisted reference")

        raw_status = record.get("status")
        if not isinstance(raw_status, str):
            return N8nExecutionObservation(
                workflow_id=workflow_id,
                execution_id=execution_id,
                status="uncertain",
                terminal=False,
                evidence="n8n execution status is missing or malformed",
            )
        status, terminal, evidence = self._STATUS_MAP.get(
            raw_status.lower(),
            ("uncertain", False, "n8n returned an unrecognized execution state"),
        )
        return N8nExecutionObservation(
            workflow_id=workflow_id,
            execution_id=execution_id,
            status=status,
            terminal=terminal,
            evidence=evidence,
        )
