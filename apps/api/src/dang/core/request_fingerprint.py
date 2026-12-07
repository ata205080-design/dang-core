from __future__ import annotations

import hashlib
import json
from typing import Literal

AgentDataClassification = Literal["public", "internal", "confidential", "restricted"]
FINGERPRINT_VERSION = 1
_MAX_CANONICAL_INPUT_BYTES = 96 * 1024


def canonical_agent_request_fingerprint(
    *,
    user_request: str,
    language: str,
    data_classification: AgentDataClassification,
    knowledge_context: str = "",
    conversation_context: str = "",
) -> tuple[int, str]:
    """Return a versioned digest of caller-controlled Agent request inputs.

    The raw request and context are canonicalized in memory only. Only the SHA-256
    digest is intended for durable storage. Authentication tokens, trace IDs,
    retrieved RAG results, and tool outputs are deliberately not accepted here.
    """
    fields = {
        "user_request": (user_request, 1, 32_000),
        "language": (language, 2, 16),
        "knowledge_context": (knowledge_context, 0, 32_000),
        "conversation_context": (conversation_context, 0, 16_000),
    }
    for name, (value, minimum, maximum) in fields.items():
        if not isinstance(value, str) or not minimum <= len(value) <= maximum:
            raise ValueError(f"Agent request fingerprint field {name} is invalid")
    if not isinstance(data_classification, str) or data_classification not in {
        "public", "internal", "confidential", "restricted"
    }:
        raise ValueError("Agent request data classification is invalid")
    normalized_language = language.strip().lower()
    if not 2 <= len(normalized_language) <= 16:
        raise ValueError("Agent request fingerprint field language is invalid")

    payload = {
        "fingerprint_version": FINGERPRINT_VERSION,
        "request": {
            "user_request": user_request,
            "language": normalized_language,
            "data_classification": data_classification,
            "knowledge_context": knowledge_context,
            "conversation_context": conversation_context,
        },
    }
    try:
        canonical = json.dumps(
            payload,
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError("Agent request fingerprint input is not canonical JSON") from exc
    if len(canonical) > _MAX_CANONICAL_INPUT_BYTES:
        raise ValueError("Agent request fingerprint input exceeds the size limit")
    return FINGERPRINT_VERSION, hashlib.sha256(canonical).hexdigest()
