from fastapi import FastAPI

from dang.lifespan import build_lifespan


class SchedulerFake:
    def __init__(self, *, fail_start: bool = False):
        self.running = False
        self.fail_start = fail_start
        self.started = 0
        self.stopped = 0

    def start(self):
        self.started += 1
        if self.fail_start:
            raise RuntimeError("scheduler failed to start")
        self.running = True

    def shutdown(self, *, wait: bool):
        assert wait is False
        self.stopped += 1
        self.running = False


async def test_lifespan_starts_and_stops_both_schedulers():
    operation = SchedulerFake()
    knowledge = SchedulerFake()
    workflow = SchedulerFake()
    app = FastAPI(lifespan=build_lifespan(
        operation_scheduler=operation,
        knowledge_scheduler=knowledge,
        workflow_scheduler=workflow,
    ))

    async with app.router.lifespan_context(app):
        assert operation.running
        assert knowledge.running
        assert workflow.running

    assert operation.started == 1
    assert knowledge.started == 1
    assert workflow.started == 1
    assert workflow.stopped == 1
    assert knowledge.stopped == 1
    assert operation.stopped == 1


async def test_lifespan_does_not_stop_scheduler_that_failed_to_start():
    operation = SchedulerFake()
    knowledge = SchedulerFake(fail_start=True)
    app = FastAPI(lifespan=build_lifespan(
        operation_scheduler=operation,
        knowledge_scheduler=knowledge,
    ))

    try:
        async with app.router.lifespan_context(app):
            raise AssertionError("startup should have failed")
    except RuntimeError as exc:
        assert "scheduler failed to start" in str(exc)

    assert operation.running is False
    assert operation.stopped == 1
    assert knowledge.stopped == 0


async def test_lifespan_supports_no_optional_schedulers():
    app = FastAPI(lifespan=build_lifespan())
    async with app.router.lifespan_context(app):
        assert app

async def test_lifespan_stops_operation_scheduler_even_if_knowledge_shutdown_fails():
    operation = SchedulerFake()
    knowledge = SchedulerFake()
    original_shutdown = knowledge.shutdown

    def failing_shutdown(*, wait: bool):
        original_shutdown(wait=wait)
        raise RuntimeError("knowledge shutdown failed")

    knowledge.shutdown = failing_shutdown
    app = FastAPI(lifespan=build_lifespan(
        operation_scheduler=operation,
        knowledge_scheduler=knowledge,
    ))

    try:
        async with app.router.lifespan_context(app):
            pass
    except RuntimeError as exc:
        assert "knowledge shutdown failed" in str(exc)

    assert knowledge.stopped == 1
    assert operation.stopped == 1
    assert operation.running is False


async def test_lifespan_stops_workflow_scheduler_when_later_shutdown_fails():
    workflow = SchedulerFake()
    knowledge = SchedulerFake()
    original_shutdown = knowledge.shutdown

    def failing_shutdown(*, wait: bool):
        original_shutdown(wait=wait)
        raise RuntimeError("knowledge shutdown failed")

    knowledge.shutdown = failing_shutdown
    app = FastAPI(lifespan=build_lifespan(
        workflow_scheduler=workflow,
        knowledge_scheduler=knowledge,
    ))

    try:
        async with app.router.lifespan_context(app):
            pass
    except RuntimeError as exc:
        assert "knowledge shutdown failed" in str(exc)

    assert workflow.stopped == 1
    assert workflow.running is False
