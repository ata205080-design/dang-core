from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Literal, Protocol
from uuid import UUID


class DurableStepJournalError(RuntimeError):
    """Raised when a durable tool-step boundary cannot be safely persisted."""


class DurableStepPersistence(Protocol):
    async def get_run_resume_state(
        self, *, organization_id: UUID, run_id: UUID
    ) -> dict | None: ...

    async def record_run_step(
        self,
        *,
        organization_id: UUID,
        run_id: UUID,
        step_index: int,
        step_type: str,
        status: str,
        input_snapshot: dict,
        output_snapshot: dict | None = None,
        tool_key: str | None = None,
        execution_target_ref: str | None = None,
        idempotency_key: str | None = None,
        external_execution_id: str | None = None,
        lease_token: UUID | None = None,
        error_code: str | None = None,
    ) -> bool: ...


@dataclass(frozen=True)
class DurableStepIntent:
    organization_id: UUID
    run_id: UUID
    step_index: int
    step_id: str
    tool_id: str
    tool_version: str
    execution_target_ref: str | None
    idempotency_key: str
    lease_token: UUID
    input_snapshot: dict


_STEP_INTENT_TYPE = "harness.tool_intent.v1"
_STEP_SCHEMA_VERSION = 1
_MAX_FINGERPRINT_BYTES = 64 * 1024
_TERMINAL_STEP_STATUSES = frozenset({"succeeded", "failed", "skipped", "awaiting_approval"})


def _digest_json(value: Any) -> str:
    try:
        encoded = json.dumps(
            value,
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise DurableStepJournalError("DURABLE_STEP_PAYLOAD_NOT_JSON") from exc
    if len(encoded) > _MAX_FINGERPRINT_BYTES:
        raise DurableStepJournalError("DURABLE_STEP_PAYLOAD_TOO_LARGE")
    return hashlib.sha256(encoded).hexdigest()


class DurableStepJournal:
    """Persist a tool intent before dispatch and its outcome after classification.

    Only digests and execution metadata are stored here. Raw tool arguments and
    result payloads are never copied into the journal snapshots. An unresolved
    intent blocks creation of another tool intent until recovery classifies it.
    """

    def __init__(self, persistence: DurableStepPersistence) -> None:
        self._persistence = persistence

    @staticmethod
    def _steps_from_state(state: dict | None, *, run_id: UUID) -> list[dict]:
        if not isinstance(state, dict) or state.get("run_id") != str(run_id):
            raise DurableStepJournalError("DURABLE_STEP_RUN_STATE_INVALID")
        steps = state.get("steps")
        if not isinstance(steps, list):
            raise DurableStepJournalError("DURABLE_STEP_RUN_STEPS_INVALID")
        for index, step in enumerate(steps):
            if (
                not isinstance(step, dict)
                or type(step.get("step_index")) is not int
                or step["step_index"] != index
            ):
                raise DurableStepJournalError("DURABLE_STEP_INDEX_SEQUENCE_INVALID")
        return steps

    async def begin_tool_step(
        self,
        *,
        organization_id: UUID,
        run_id: UUID,
        step_id: str,
        tool_id: str,
        tool_version: str,
        arguments: dict,
        idempotency_key: str,
        lease_token: UUID,
        execution_target_ref: str | None = None,
    ) -> DurableStepIntent:
        if not all(isinstance(value, UUID) for value in (organization_id, run_id, lease_token)):
            raise DurableStepJournalError("DURABLE_STEP_IDENTITY_OR_LEASE_INVALID")
        if not isinstance(step_id, str) or not 1 <= len(step_id) <= 32:
            raise DurableStepJournalError("DURABLE_STEP_ID_INVALID")
        if not isinstance(tool_id, str) or not 1 <= len(tool_id) <= 128:
            raise DurableStepJournalError("DURABLE_STEP_TOOL_ID_INVALID")
        if not isinstance(tool_version, str) or not 1 <= len(tool_version) <= 64:
            raise DurableStepJournalError("DURABLE_STEP_TOOL_VERSION_INVALID")
        if not isinstance(arguments, dict):
            raise DurableStepJournalError("DURABLE_STEP_ARGUMENTS_INVALID")
        if (
            not isinstance(idempotency_key, str)
            or len(idempotency_key) != 64
            or any(character not in "0123456789abcdef" for character in idempotency_key)
        ):
            raise DurableStepJournalError("DURABLE_STEP_IDEMPOTENCY_KEY_INVALID")
        if execution_target_ref is not None and (
            not isinstance(execution_target_ref, str)
            or not 1 <= len(execution_target_ref) <= 128
        ):
            raise DurableStepJournalError("DURABLE_STEP_TARGET_REF_INVALID")

        state = await self._persistence.get_run_resume_state(
            organization_id=organization_id,
            run_id=run_id,
        )
        steps = self._steps_from_state(state, run_id=run_id)
        if any(
            step.get("step_type") == _STEP_INTENT_TYPE
            and step.get("status") in {"running", "awaiting_approval"}
            for step in steps
        ):
            raise DurableStepJournalError("DURABLE_STEP_UNRESOLVED_INTENT_EXISTS")

        input_snapshot = {
            "schema_version": _STEP_SCHEMA_VERSION,
            "step_id": step_id,
            "tool_id": tool_id,
            "tool_version": tool_version,
            "arguments_fingerprint": _digest_json(arguments),
        }
        step_index = len(steps)
        saved = await self._persistence.record_run_step(
            organization_id=organization_id,
            run_id=run_id,
            step_index=step_index,
            step_type=_STEP_INTENT_TYPE,
            status="running",
            input_snapshot=input_snapshot,
            output_snapshot={},
            tool_key=tool_id,
            execution_target_ref=execution_target_ref,
            idempotency_key=idempotency_key,
            lease_token=lease_token,
        )
        if saved is not True:
            raise DurableStepJournalError("DURABLE_STEP_INTENT_WRITE_REJECTED")
        return DurableStepIntent(
            organization_id=organization_id,
            run_id=run_id,
            step_index=step_index,
            step_id=step_id,
            tool_id=tool_id,
            tool_version=tool_version,
            execution_target_ref=execution_target_ref,
            idempotency_key=idempotency_key,
            lease_token=lease_token,
            input_snapshot=input_snapshot,
        )

    async def attach_external_execution(
        self,
        intent: DurableStepIntent,
        *,
        lease_token: UUID,
        external_execution_id: str,
    ) -> None:
        """Attach a provider execution identity without marking the step complete."""
        if not isinstance(intent, DurableStepIntent):
            raise DurableStepJournalError("DURABLE_STEP_INTENT_INVALID")
        if not isinstance(lease_token, UUID) or lease_token != intent.lease_token:
            raise DurableStepJournalError("DURABLE_STEP_LEASE_TOKEN_MISMATCH")
        if (
            not isinstance(external_execution_id, str)
            or not 1 <= len(external_execution_id.strip()) <= 128
        ):
            raise DurableStepJournalError("DURABLE_STEP_EXTERNAL_EXECUTION_ID_INVALID")
        saved = await self._persistence.record_run_step(
            organization_id=intent.organization_id,
            run_id=intent.run_id,
            step_index=intent.step_index,
            step_type=_STEP_INTENT_TYPE,
            status="running",
            input_snapshot=intent.input_snapshot,
            output_snapshot={
                "schema_version": _STEP_SCHEMA_VERSION,
                "status": "accepted",
                "external_execution_attached": True,
            },
            tool_key=intent.tool_id,
            execution_target_ref=intent.execution_target_ref,
            idempotency_key=intent.idempotency_key,
            external_execution_id=external_execution_id.strip(),
            lease_token=lease_token,
        )
        if saved is not True:
            raise DurableStepJournalError("DURABLE_STEP_EXTERNAL_ID_WRITE_REJECTED")

    async def finish_tool_step(
        self,
        intent: DurableStepIntent,
        *,
        lease_token: UUID,
        status: Literal["succeeded", "failed", "skipped", "awaiting_approval"],
        result: dict | None = None,
        external_execution_id: str | None = None,
        error_code: str | None = None,
    ) -> None:
        if not isinstance(intent, DurableStepIntent):
            raise DurableStepJournalError("DURABLE_STEP_INTENT_INVALID")
        if not isinstance(lease_token, UUID) or lease_token != intent.lease_token:
            raise DurableStepJournalError("DURABLE_STEP_LEASE_TOKEN_MISMATCH")
        if status not in _TERMINAL_STEP_STATUSES:
            raise DurableStepJournalError("DURABLE_STEP_STATUS_INVALID")
        if result is not None and not isinstance(result, dict):
            raise DurableStepJournalError("DURABLE_STEP_RESULT_INVALID")
        result_fingerprint = _digest_json(result) if result is not None else None
        output_snapshot = {
            "schema_version": _STEP_SCHEMA_VERSION,
            "status": status,
            "result_fingerprint": result_fingerprint,
        }
        saved = await self._persistence.record_run_step(
            organization_id=intent.organization_id,
            run_id=intent.run_id,
            step_index=intent.step_index,
            step_type=_STEP_INTENT_TYPE,
            status=status,
            input_snapshot=intent.input_snapshot,
            output_snapshot=output_snapshot,
            tool_key=intent.tool_id,
            execution_target_ref=intent.execution_target_ref,
            idempotency_key=intent.idempotency_key,
            external_execution_id=external_execution_id,
            lease_token=lease_token,
            error_code=error_code,
        )
        if saved is not True:
            raise DurableStepJournalError("DURABLE_STEP_OUTCOME_WRITE_REJECTED")
