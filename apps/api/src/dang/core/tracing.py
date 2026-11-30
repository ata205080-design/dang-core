"""Request correlation context without coupling to a tracing vendor."""

from __future__ import annotations

from contextvars import ContextVar, Token
from uuid import UUID

_request_id: ContextVar[str | None] = ContextVar("dang_request_id", default=None)
_trace_id: ContextVar[str | None] = ContextVar("dang_trace_id", default=None)


def bind_correlation_ids(
    *,
    request_id: UUID | str,
    trace_id: UUID | str,
) -> tuple[Token[str | None], Token[str | None]]:
    """Bind trusted correlation identifiers for the current async context."""
    request_token = _request_id.set(str(request_id))
    trace_token = _trace_id.set(str(trace_id))
    return request_token, trace_token


def reset_correlation_ids(
    tokens: tuple[Token[str | None], Token[str | None]],
) -> None:
    """Restore the previous context after a request or task completes."""
    request_token, trace_token = tokens
    _trace_id.reset(trace_token)
    _request_id.reset(request_token)


def current_request_id() -> str | None:
    return _request_id.get()


def current_trace_id() -> str | None:
    return _trace_id.get()
