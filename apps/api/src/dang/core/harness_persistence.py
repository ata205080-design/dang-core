from __future__ import annotations

import json
from typing import Any, Protocol
from uuid import UUID

from dang.core.harness import HarnessSnapshot


class HarnessPersistenceError(RuntimeError):
    """Raised when a durable Harness checkpoint cannot be safely saved or restored."""


class RunStepPersistence(Protocol):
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


_CHECKPOINT_STEP_TYPE = "harness.checkpoint.v1"
_CHECKPOINT_SCHEMA_VERSION = 1
_MAX_CHECKPOINT_BYTES = 48 * 1024
_SENSITIVE_KEY_PARTS = (
    "password",
    "secret",
    "token",
    "authorization",
    "cookie",
    "credential",
    "apikey",
    "privatekey",
    "signingkey",
    "jwt",
    "bearer",
)


def _contains_sensitive_key(value: Any) -> bool:
    if isinstance(value, dict):
        for key, child in value.items():
            # Normalize separators and camelCase so credential keys cannot evade
            # the denylist through spelling variations (for example privateKey).
            normalized = "".join(character for character in str(key).lower() if character.isalnum())
            if any(part in normalized for part in _SENSITIVE_KEY_PARTS):
                return True
            if _contains_sensitive_key(child):
                return True
    elif isinstance(value, list):
        return any(_contains_sensitive_key(item) for item in value)
    return False


class SupabaseHarnessCheckpointStore:
    """Append-only Harness snapshots over the existing tenant-scoped run-step RPCs.

    The caller must create the agent_runs row and hold its active run lease.
    Database lease-fencing triggers validate every write. This adapter does not
    create runs, acquire leases, or alter the database schema.
    """

    def __init__(self, persistence: RunStepPersistence):
        self._persistence = persistence

    @staticmethod
    def _encode(snapshot: HarnessSnapshot) -> dict[str, Any]:
        payload = {
            "schema_version": _CHECKPOINT_SCHEMA_VERSION,
            "snapshot": snapshot.model_dump(mode="json"),
        }
        try:
            encoded = json.dumps(
                payload,
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
            ).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise HarnessPersistenceError("HARNESS_CHECKPOINT_NOT_JSON") from exc
        if len(encoded) > _MAX_CHECKPOINT_BYTES:
            raise HarnessPersistenceError("HARNESS_CHECKPOINT_TOO_LARGE")
        if _contains_sensitive_key(snapshot.checkpoint):
            raise HarnessPersistenceError("HARNESS_CHECKPOINT_CONTAINS_SECRET_FIELD")
        return payload

    @staticmethod
    def _validate_run_state(
        state: dict | None, *, organization_id: UUID, run_id: UUID
    ) -> list[dict]:
        if state is None:
            raise HarnessPersistenceError("HARNESS_RUN_NOT_FOUND")
        if not isinstance(state, dict) or state.get("run_id") != str(run_id):
            raise HarnessPersistenceError("HARNESS_RUN_STATE_ID_MISMATCH")
        steps = state.get("steps")
        if not isinstance(steps, list):
            raise HarnessPersistenceError("HARNESS_RUN_STEPS_INVALID")
        for index, step in enumerate(steps):
            if (
                not isinstance(step, dict)
                or type(step.get("step_index")) is not int
                or step["step_index"] != index
            ):
                raise HarnessPersistenceError("HARNESS_RUN_STEPS_NOT_CONTIGUOUS")
        return steps

    async def save(
        self,
        snapshot: HarnessSnapshot,
        *,
        lease_token: UUID,
    ) -> HarnessSnapshot:
        """Append a fenced checkpoint; each save receives a fresh run-step index."""
        if not isinstance(lease_token, UUID):
            raise HarnessPersistenceError("HARNESS_ACTIVE_LEASE_REQUIRED")
        payload = self._encode(snapshot)
        state = await self._persistence.get_run_resume_state(
            organization_id=snapshot.organization_id,
            run_id=snapshot.run_id,
        )
        steps = self._validate_run_state(
            state,
            organization_id=snapshot.organization_id,
            run_id=snapshot.run_id,
        )
        latest = self._decode_latest_checkpoint(
            steps,
            organization_id=snapshot.organization_id,
            run_id=snapshot.run_id,
        )
        if latest is not None and snapshot.version <= latest.version:
            raise HarnessPersistenceError("HARNESS_CHECKPOINT_VERSION_STALE")
        saved = await self._persistence.record_run_step(
            organization_id=snapshot.organization_id,
            run_id=snapshot.run_id,
            step_index=len(steps),
            step_type=_CHECKPOINT_STEP_TYPE,
            status="succeeded",
            input_snapshot={
                "kind": _CHECKPOINT_STEP_TYPE,
                "schema_version": _CHECKPOINT_SCHEMA_VERSION,
                "checkpoint_version": snapshot.checkpoint_version,
            },
            output_snapshot=payload,
            lease_token=lease_token,
        )
        if saved is not True:
            raise HarnessPersistenceError("HARNESS_CHECKPOINT_WRITE_REJECTED")
        return snapshot

    @staticmethod
    def _decode_latest_checkpoint(
        steps: list[dict],
        *,
        organization_id: UUID,
        run_id: UUID,
    ) -> HarnessSnapshot | None:
        candidates = [
            step for step in steps
            if step.get("step_type") == _CHECKPOINT_STEP_TYPE
        ]
        if not candidates:
            return None
        latest = candidates[-1]
        if latest.get("status") != "succeeded":
            raise HarnessPersistenceError("HARNESS_CHECKPOINT_NOT_COMMITTED")
        output = latest.get("output_snapshot")
        if not isinstance(output, dict):
            raise HarnessPersistenceError("HARNESS_CHECKPOINT_PAYLOAD_INVALID")
        if output.get("schema_version") != _CHECKPOINT_SCHEMA_VERSION:
            raise HarnessPersistenceError("HARNESS_CHECKPOINT_SCHEMA_UNSUPPORTED")
        raw_snapshot = output.get("snapshot")
        if not isinstance(raw_snapshot, dict):
            raise HarnessPersistenceError("HARNESS_CHECKPOINT_PAYLOAD_INVALID")
        try:
            snapshot = HarnessSnapshot.model_validate(raw_snapshot)
        except Exception as exc:
            raise HarnessPersistenceError("HARNESS_CHECKPOINT_SNAPSHOT_INVALID") from exc
        if snapshot.organization_id != organization_id or snapshot.run_id != run_id:
            raise HarnessPersistenceError("HARNESS_CHECKPOINT_TENANT_OR_RUN_MISMATCH")
        if _contains_sensitive_key(snapshot.checkpoint):
            raise HarnessPersistenceError("HARNESS_CHECKPOINT_CONTAINS_SECRET_FIELD")
        return snapshot

    async def load_latest(
        self, *, organization_id: UUID, run_id: UUID
    ) -> HarnessSnapshot | None:
        """Restore the newest valid checkpoint without falling back past corruption."""
        state = await self._persistence.get_run_resume_state(
            organization_id=organization_id,
            run_id=run_id,
        )
        steps = self._validate_run_state(
            state,
            organization_id=organization_id,
            run_id=run_id,
        )
        return self._decode_latest_checkpoint(
            steps,
            organization_id=organization_id,
            run_id=run_id,
        )
