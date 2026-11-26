from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol
from uuid import UUID


class ToolEffectVerifier(Protocol):
    async def verify_effect(
        self,
        *,
        organization_id: UUID,
        run_id: UUID,
        step: dict[str, Any],
        evidence_reference: str,
    ) -> bool: ...


class ToolEffectVerifierRegistry:
    """Dispatches recovery checks only to explicitly registered tool verifiers."""

    def __init__(self, verifiers: Mapping[str, ToolEffectVerifier] | None = None) -> None:
        self._verifiers = dict(verifiers or {})
        if any(not key.strip() for key in self._verifiers):
            raise ValueError("Verifier keys must be non-empty tool identifiers")

    async def verify_effect(
        self,
        *,
        organization_id: UUID,
        run_id: UUID,
        step: dict[str, Any],
        evidence_reference: str,
    ) -> bool:
        tool_key = step.get("tool_key")
        if not isinstance(tool_key, str) or not tool_key.strip():
            return False
        verifier = self._verifiers.get(tool_key)
        if verifier is None:
            return False
        return await verifier.verify_effect(
            organization_id=organization_id,
            run_id=run_id,
            step=step,
            evidence_reference=evidence_reference,
        ) is True
