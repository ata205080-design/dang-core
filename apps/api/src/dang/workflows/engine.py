from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from dang.workflows.context import WorkflowContextCodec, WorkflowContextError
from dang.workflows.definitions import (
    WorkflowDefinition,
    validate_workflow_definition,
)
from dang.workflows.persistence import (
    SupabaseWorkflowRepository,
    WorkflowRecoveryReport,
    WorkflowStepLease,
)


TriggerKind = Literal["manual", "event"]
_STEP_COMPLETION_STATES = frozenset(
    {"completed", "failed", "waiting", "unknown_outcome", "quarantined"}
)
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class WorkflowAdmissionError(ValueError):
    """Raised when a workflow request fails trusted admission validation."""


def _require_uuid(value: UUID, code: str) -> None:
    if not isinstance(value, UUID) or value.int == 0:
        raise WorkflowAdmissionError(code)


class WorkflowEngine:
    """Coordinates definition validation and durable workflow state admission.

    Node execution, public triggers, scheduling, and runtime composition are deliberately
    separate phases. This class never executes Python, calls providers, or dispatches tools.
    """

    def __init__(
        self, repository: SupabaseWorkflowRepository, *, context_codec: WorkflowContextCodec | None = None
    ) -> None:
        self._repository = repository
        self._context_codec = context_codec

    def _require_context_codec(self) -> WorkflowContextCodec:
        if self._context_codec is None:
            raise WorkflowContextError("WORKFLOW_CONTEXT_DISABLED")
        return self._context_codec

    async def load_context(
        self, *, organization_id: UUID, workflow_run_id: UUID, node_id: str | None = None
    ) -> dict[str, Any]:
        codec = self._require_context_codec()
        record = await self._repository.load_context_record(
            organization_id=organization_id, workflow_run_id=workflow_run_id, node_id=node_id
        )
        if node_id is None:
            run_key = record.get("run_key")
            if not isinstance(run_key, str) or not _SHA256.fullmatch(run_key):
                raise WorkflowContextError("WORKFLOW_CONTEXT_UNAVAILABLE")
            scope = ("input", str(organization_id), run_key)
        else:
            generation = record.get("generation")
            if type(generation) is not int or generation < 1:
                raise WorkflowContextError("WORKFLOW_CONTEXT_UNAVAILABLE")
            scope = ("output", str(organization_id), str(workflow_run_id), node_id, str(generation))
        return codec.open(record.get("envelope"), commitment=record.get("commitment"), scope=scope)


    async def publish_definition(
        self,
        *,
        organization_id: UUID,
        workflow_registry_id: UUID,
        expected_workflow_key: str,
        version: int,
        actor_user_id: UUID,
        payload: dict[str, Any],
    ) -> tuple[UUID, WorkflowDefinition]:
        _require_uuid(organization_id, "WORKFLOW_ORGANIZATION_ID_INVALID")
        _require_uuid(workflow_registry_id, "WORKFLOW_REGISTRY_ID_INVALID")
        _require_uuid(actor_user_id, "WORKFLOW_ACTOR_ID_INVALID")
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise WorkflowAdmissionError("WORKFLOW_VERSION_INVALID")
        definition = validate_workflow_definition(payload)
        if not isinstance(expected_workflow_key, str) or definition.workflow_key != expected_workflow_key:
            raise WorkflowAdmissionError("WORKFLOW_REGISTRY_KEY_MISMATCH")
        if definition.version != version:
            raise WorkflowAdmissionError("WORKFLOW_VERSION_MISMATCH")
        definition_id = await self._repository.create_definition_version(
            organization_id=organization_id,
            workflow_registry_id=workflow_registry_id,
            version=version,
            definition=definition.model_dump(mode="json"),
            definition_digest=definition.definition_digest(),
            actor_user_id=actor_user_id,
        )
        return definition_id, definition

    async def start_run(
        self,
        *,
        organization_id: UUID,
        workflow_registry_id: UUID,
        definition_version_id: UUID,
        trigger_kind: TriggerKind,
        trigger_ref: str | None,
        actor_user_id: UUID | None,
        idempotency_key: str,
        trigger_context_digest: str | None = None,
        input_data: dict[str, Any] | None = None,
    ) -> UUID:
        _require_uuid(organization_id, "WORKFLOW_ORGANIZATION_ID_INVALID")
        _require_uuid(workflow_registry_id, "WORKFLOW_REGISTRY_ID_INVALID")
        _require_uuid(definition_version_id, "WORKFLOW_DEFINITION_VERSION_ID_INVALID")
        if actor_user_id is not None:
            _require_uuid(actor_user_id, "WORKFLOW_ACTOR_ID_INVALID")
        if not isinstance(trigger_kind, str) or trigger_kind not in {"manual", "event"}:
            raise WorkflowAdmissionError("WORKFLOW_TRIGGER_UNSUPPORTED")
        if trigger_kind == "manual" and actor_user_id is None:
            raise WorkflowAdmissionError("WORKFLOW_ACTOR_REQUIRED")
        if trigger_kind == "event" and trigger_context_digest is None and input_data is None:
            raise WorkflowAdmissionError("WORKFLOW_EVENT_CONTEXT_DIGEST_REQUIRED")
        if not isinstance(idempotency_key, str) or not idempotency_key.strip():
            raise WorkflowAdmissionError("WORKFLOW_IDEMPOTENCY_KEY_REQUIRED")
        if len(idempotency_key) > 512:
            raise WorkflowAdmissionError("WORKFLOW_IDEMPOTENCY_KEY_TOO_LONG")
        if trigger_ref is not None and (
            not isinstance(trigger_ref, str)
            or len(trigger_ref) > 160
            or not re.fullmatch(r"[A-Za-z0-9._:/@+-]{1,160}", trigger_ref)
        ):
            raise WorkflowAdmissionError("WORKFLOW_TRIGGER_REF_INVALID")
        if trigger_context_digest is not None and (
            not isinstance(trigger_context_digest, str)
            or not _SHA256.fullmatch(trigger_context_digest)
        ):
            raise WorkflowAdmissionError("WORKFLOW_TRIGGER_DIGEST_INVALID")

        idempotency_material = {
            "organization_id": str(organization_id),
            "workflow_registry_id": str(workflow_registry_id),
            "actor_user_id": str(actor_user_id) if actor_user_id else None,
            "idempotency_key": idempotency_key.strip(),
        }
        idempotency_hash = hashlib.sha256(
            json.dumps(
                idempotency_material,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=True,
            ).encode("utf-8")
        ).hexdigest()
        extra: dict[str, Any] = {}
        if input_data is not None:
            if trigger_context_digest is not None:
                raise WorkflowContextError("WORKFLOW_CONTEXT_DIGEST_CONFLICT")
            trigger_context_digest, extra["sealed_input"] = self._require_context_codec().seal(
                input_data, scope=("input", str(organization_id), idempotency_hash)
            )
        fingerprint_input = {
            "organization_id": str(organization_id),
            "workflow_registry_id": str(workflow_registry_id),
            "definition_version_id": str(definition_version_id),
            "trigger_kind": trigger_kind,
            "trigger_ref": trigger_ref,
            "actor_user_id": str(actor_user_id) if actor_user_id else None,
            "trigger_context_digest": trigger_context_digest,
        }
        fingerprint = hashlib.sha256(
            json.dumps(
                fingerprint_input,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=True,
            ).encode("utf-8")
        ).hexdigest()
        return await self._repository.create_run(
            organization_id=organization_id,
            workflow_registry_id=workflow_registry_id,
            definition_version_id=definition_version_id,
            trigger_kind=trigger_kind,
            trigger_ref=trigger_ref,
            actor_user_id=actor_user_id,
            idempotency_key_hash=idempotency_hash,
            trigger_fingerprint=fingerprint,
            trigger_context_digest=trigger_context_digest,
            **extra,
        )

    async def claim_step(
        self,
        *,
        organization_id: UUID,
        workflow_run_id: UUID,
        node_id: str,
        lease_token: UUID,
        lease_seconds: int = 60,
    ) -> WorkflowStepLease:
        _require_uuid(organization_id, "WORKFLOW_ORGANIZATION_ID_INVALID")
        _require_uuid(workflow_run_id, "WORKFLOW_RUN_ID_INVALID")
        _require_uuid(lease_token, "WORKFLOW_LEASE_TOKEN_INVALID")
        if not isinstance(node_id, str) or not re.fullmatch(
            r"[A-Za-z][A-Za-z0-9_-]{0,47}", node_id
        ):
            raise WorkflowAdmissionError("WORKFLOW_NODE_ID_INVALID")
        if (
            isinstance(lease_seconds, bool) or not isinstance(lease_seconds, int)
            or not 5 <= lease_seconds <= 300
        ):
            raise WorkflowAdmissionError("WORKFLOW_LEASE_DURATION_INVALID")
        return await self._repository.claim_step(
            organization_id=organization_id,
            workflow_run_id=workflow_run_id,
            node_id=node_id,
            lease_token=lease_token,
            lease_seconds=lease_seconds,
        )

    async def complete_step(
        self,
        *,
        organization_id: UUID,
        workflow_run_id: UUID,
        node_id: str,
        lease_token: UUID,
        lease_generation: int,
        status: str,
        output_digest: str | None = None,
        output_ref: str | None = None,
        error_code: str | None = None,
        resume_at: datetime | None = None,
        output_data: dict[str, Any] | None = None,
    ) -> str:
        _require_uuid(organization_id, "WORKFLOW_ORGANIZATION_ID_INVALID")
        _require_uuid(workflow_run_id, "WORKFLOW_RUN_ID_INVALID")
        _require_uuid(lease_token, "WORKFLOW_LEASE_TOKEN_INVALID")
        if not isinstance(node_id, str) or not re.fullmatch(
            r"[A-Za-z][A-Za-z0-9_-]{0,47}", node_id
        ):
            raise WorkflowAdmissionError("WORKFLOW_NODE_ID_INVALID")
        if not isinstance(status, str) or status not in _STEP_COMPLETION_STATES:
            raise WorkflowAdmissionError("WORKFLOW_STEP_RESULT_INVALID")
        if (
            isinstance(lease_generation, bool) or not isinstance(lease_generation, int)
            or lease_generation < 1
        ):
            raise WorkflowAdmissionError("WORKFLOW_LEASE_GENERATION_INVALID")
        if output_digest is not None and (
            not isinstance(output_digest, str) or not _SHA256.fullmatch(output_digest)
        ):
            raise WorkflowAdmissionError("WORKFLOW_OUTPUT_DIGEST_INVALID")
        if output_ref is not None and (
            not isinstance(output_ref, str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,511}", output_ref)
        ):
            raise WorkflowAdmissionError("WORKFLOW_OUTPUT_REF_INVALID")
        if status in {"failed", "unknown_outcome", "quarantined"}:
            if not isinstance(error_code, str) or not re.fullmatch(
                r"[A-Z0-9_]{1,96}", error_code
            ):
                raise WorkflowAdmissionError("WORKFLOW_ERROR_CODE_REQUIRED")
        elif error_code is not None and (
            not isinstance(error_code, str)
            or not re.fullmatch(r"[A-Z0-9_]{1,96}", error_code)
        ):
            raise WorkflowAdmissionError("WORKFLOW_ERROR_CODE_INVALID")
        extra: dict[str, Any] = {}
        if output_data is not None:
            if status != "completed" or output_digest is not None:
                raise WorkflowContextError("WORKFLOW_CONTEXT_OUTPUT_STATE_INVALID")
            scope = ("output", str(organization_id), str(workflow_run_id), node_id, str(lease_generation))
            output_digest, extra["sealed_output"] = self._require_context_codec().seal(output_data, scope=scope)
        return await self._repository.complete_step(
            organization_id=organization_id,
            workflow_run_id=workflow_run_id,
            node_id=node_id,
            lease_token=lease_token,
            lease_generation=lease_generation,
            status=status,
            output_digest=output_digest,
            output_ref=output_ref,
            error_code=error_code,
            resume_at=resume_at,
            **extra,
        )

    async def release_due_waits(self, *, limit: int = 100) -> int:
        return await self._repository.release_due_waits(limit=limit)

    async def reconcile_expired_steps(
        self, *, limit: int = 100, max_attempts: int = 3
    ) -> WorkflowRecoveryReport:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            raise WorkflowAdmissionError("WORKFLOW_RECOVERY_LIMIT_INVALID")
        if isinstance(max_attempts, bool) or not isinstance(max_attempts, int) or not 1 <= max_attempts <= 10:
            raise WorkflowAdmissionError("WORKFLOW_RECOVERY_ATTEMPTS_INVALID")
        return await self._repository.reconcile_expired_steps(
            limit=limit, max_attempts=max_attempts
        )

    async def cancel_run(
        self,
        *,
        organization_id: UUID,
        workflow_run_id: UUID,
        actor_user_id: UUID,
    ) -> bool:
        _require_uuid(organization_id, "WORKFLOW_ORGANIZATION_ID_INVALID")
        _require_uuid(workflow_run_id, "WORKFLOW_RUN_ID_INVALID")
        _require_uuid(actor_user_id, "WORKFLOW_ACTOR_ID_INVALID")
        return await self._repository.cancel_run(
            organization_id=organization_id,
            workflow_run_id=workflow_run_id,
            actor_user_id=actor_user_id,
        )


__all__ = ["WorkflowAdmissionError", "WorkflowEngine", "TriggerKind"]
