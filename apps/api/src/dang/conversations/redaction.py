from __future__ import annotations

import re


_SECRET_ASSIGNMENT = re.compile(
    r"(?i)\b(password|passwd|secret|api[_-]?key|access[_-]?token|refresh[_-]?token)"
    r"(\s*[:=]\s*|\s+is\s+)([^\s,;]+)"
)
_BEARER_TOKEN = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*")
_JWT_TOKEN = re.compile(
    r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"
)
_API_TOKEN = re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b")
_AWS_ACCESS_KEY = re.compile(r"\bAKIA[0-9A-Z]{16}\b")


def redact_sensitive_text(value: str) -> str:
    """Remove common credential forms before historical text enters model prompts."""
    redacted = _SECRET_ASSIGNMENT.sub(r"\1\2[REDACTED]", value)
    redacted = _BEARER_TOKEN.sub("Bearer [REDACTED]", redacted)
    redacted = _JWT_TOKEN.sub("[REDACTED_JWT]", redacted)
    redacted = _API_TOKEN.sub("[REDACTED_API_KEY]", redacted)
    return _AWS_ACCESS_KEY.sub("[REDACTED_AWS_KEY]", redacted)
