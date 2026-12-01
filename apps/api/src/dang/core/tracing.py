"""Request correlation context and ASGI middleware without vendor coupling."""

from __future__ import annotations

from contextvars import ContextVar, Token
from uuid import UUID, uuid4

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


def _validated_correlation_id(raw_value: bytes | None) -> str:
    if raw_value is not None:
        try:
            return str(UUID(raw_value.decode("ascii")))
        except (UnicodeDecodeError, ValueError, AttributeError):
            pass
    return str(uuid4())


class RequestContextMiddleware:
    """Bind per-request correlation IDs and echo them in response headers.

    Caller-supplied values are accepted only when they are valid UUIDs. These
    identifiers are for observability only and never establish user identity.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        incoming_headers = dict(scope.get("headers", ()))
        request_id = _validated_correlation_id(incoming_headers.get(b"x-request-id"))
        trace_id = _validated_correlation_id(incoming_headers.get(b"x-trace-id"))
        tokens = bind_correlation_ids(request_id=request_id, trace_id=trace_id)

        async def send_with_correlation(message):
            if message.get("type") == "http.response.start":
                headers = [
                    (name, value)
                    for name, value in message.get("headers", [])
                    if name.lower() not in {b"x-request-id", b"x-trace-id"}
                ]
                headers.extend(
                    [
                        (b"x-request-id", request_id.encode("ascii")),
                        (b"x-trace-id", trace_id.encode("ascii")),
                    ]
                )
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_correlation)
        finally:
            reset_correlation_ids(tokens)
