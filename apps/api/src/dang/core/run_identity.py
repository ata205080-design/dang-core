from __future__ import annotations

import hashlib
import json
from uuid import UUID


FINGERPRINT_VERSION = "dang-agent-run-v1"


def build_agent_run_fingerprint(
    *,
    organization_id: UUID,
    user_id: UUID,
    request_id: UUID,
    message: str,
    language: str,
    conversation_id: UUID | None = None,
) -> str:
    """Return a stable, tenant- and actor-bound fingerprint for one run request.

    This is deliberately a pure helper: persistence and execution ownership remain
    with the existing Supabase execution-persistence layer.
    """
    if not message or not message.strip():
        raise ValueError("Run message must not be empty")
    if not language or not language.strip():
        raise ValueError("Run language must not be empty")

    envelope = {
        "version": FINGERPRINT_VERSION,
        "organization_id": str(organization_id),
        "user_id": str(user_id),
        "request_id": str(request_id),
        "conversation_id": str(conversation_id) if conversation_id else None,
        "message": message,
        "language": language,
    }
    canonical = json.dumps(
        envelope,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
