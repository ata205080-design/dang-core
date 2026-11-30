from __future__ import annotations

import asyncio
import logging
from uuid import uuid4

from dang.core.logging import configure_logging
from dang.core.tracing import (
    bind_correlation_ids,
    current_request_id,
    current_trace_id,
    reset_correlation_ids,
)


def test_correlation_context_is_bound_and_restored() -> None:
    async def scenario() -> None:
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

    asyncio.run(scenario())


def test_logging_configuration_is_explicit() -> None:
    assert logging.getLogger().level in {logging.NOTSET, logging.INFO, logging.WARNING}
    configure_logging(logging.INFO)
