from __future__ import annotations

import logging
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from dang.core.logging import configure_logging
from dang.core.tracing import (
    RequestContextMiddleware,
    bind_correlation_ids,
    current_request_id,
    current_trace_id,
    reset_correlation_ids,
)


def test_correlation_context_is_bound_and_restored() -> None:
    assert current_request_id() is None
    assert current_trace_id() is None
    request_id = uuid4()
    trace_id = uuid4()
    tokens = bind_correlation_ids(request_id=request_id, trace_id=trace_id)
    try:
        assert current_request_id() == str(request_id)
        assert current_trace_id() == str(trace_id)
    finally:
        reset_correlation_ids(tokens)
    assert current_request_id() is None
    assert current_trace_id() is None


def test_logging_configuration_is_explicit() -> None:
    configure_logging(logging.INFO)


def test_request_middleware_propagates_valid_correlation_ids() -> None:
    app = FastAPI()
    app.add_middleware(RequestContextMiddleware)

    @app.get("/context")
    async def context(request: Request) -> dict[str, str | None]:
        return {
            "request_id": current_request_id(),
            "trace_id": current_trace_id(),
        }

    request_id = str(uuid4())
    trace_id = str(uuid4())
    response = TestClient(app).get(
        "/context",
        headers={"X-Request-ID": request_id, "X-Trace-ID": trace_id},
    )

    assert response.status_code == 200
    assert response.json() == {"request_id": request_id, "trace_id": trace_id}
    assert response.headers["X-Request-ID"] == request_id
    assert response.headers["X-Trace-ID"] == trace_id
    assert current_request_id() is None
    assert current_trace_id() is None


def test_request_middleware_replaces_invalid_correlation_ids() -> None:
    app = FastAPI()
    app.add_middleware(RequestContextMiddleware)

    @app.get("/context")
    async def context() -> dict[str, str | None]:
        return {
            "request_id": current_request_id(),
            "trace_id": current_trace_id(),
        }

    response = TestClient(app).get(
        "/context",
        headers={"X-Request-ID": "not-a-uuid", "X-Trace-ID": "also-invalid"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["request_id"] == response.headers["X-Request-ID"]
    assert payload["trace_id"] == response.headers["X-Trace-ID"]
    assert payload["request_id"] != "not-a-uuid"
    assert payload["trace_id"] != "also-invalid"
