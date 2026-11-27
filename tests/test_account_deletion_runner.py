import asyncio

import pytest

from dang.privacy.runner import run_account_deletion_worker


class ExecutorFake:
    def __init__(self, results=(), error=None):
        self.results = iter(results)
        self.error = error
        self.calls = 0

    async def process_one(self):
        self.calls += 1
        if self.error is not None:
            raise self.error
        try:
            result = next(self.results)
        except StopIteration:
            result = None
        return result


@pytest.mark.asyncio
async def test_runner_stops_cleanly_when_stop_requested_during_idle_wait():
    stop = asyncio.Event()
    executor = ExecutorFake([None])

    async def stop_soon():
        await asyncio.sleep(0)
        stop.set()

    stopper = asyncio.create_task(stop_soon())
    stats = await run_account_deletion_worker(
        executor, stop_event=stop, idle_poll_seconds=0.01
    )
    await stopper

    assert stats.idle_polls == 1
    assert stats.claimed_jobs == 0
    assert executor.calls == 1


@pytest.mark.asyncio
async def test_runner_counts_successful_jobs_and_idle_polls_until_shutdown():
    stop = asyncio.Event()
    executor = ExecutorFake(["completed", None])

    async def stop_after_two_calls():
        while executor.calls < 2:
            await asyncio.sleep(0)
        stop.set()

    stopper = asyncio.create_task(stop_after_two_calls())
    stats = await run_account_deletion_worker(
        executor, stop_event=stop, idle_poll_seconds=0.01
    )
    await stopper

    assert stats.claimed_jobs == 1
    assert stats.idle_polls == 1
    assert stats.failed_jobs == 0


@pytest.mark.asyncio
async def test_runner_backs_off_after_failure_and_continues():
    stop = asyncio.Event()
    calls = 0

    class FailsOnce:
        async def process_one(self):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("temporary failure")
            stop.set()
            return "completed"

    stats = await run_account_deletion_worker(
        FailsOnce(), stop_event=stop, error_backoff_seconds=0.01
    )
    assert calls == 2
    assert stats.failed_jobs == 1
    assert stats.claimed_jobs == 1


@pytest.mark.asyncio
async def test_runner_propagates_task_cancellation():
    stop = asyncio.Event()

    class BlockingExecutor:
        async def process_one(self):
            await asyncio.Event().wait()

    task = asyncio.create_task(
        run_account_deletion_worker(BlockingExecutor(), stop_event=stop)
    )
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("value", "exception"),
    [
        (True, TypeError),
        ("5", TypeError),
        (0, ValueError),
        (-1, ValueError),
        (301, ValueError),
        (float("inf"), ValueError),
        (float("nan"), ValueError),
    ],
)
async def test_runner_rejects_unsafe_poll_intervals(value, exception):
    with pytest.raises(exception):
        await run_account_deletion_worker(
            ExecutorFake(), stop_event=asyncio.Event(), idle_poll_seconds=value
        )


@pytest.mark.asyncio
async def test_runner_returns_immediately_when_shutdown_is_already_requested():
    stop = asyncio.Event()
    stop.set()
    executor = ExecutorFake()
    stats = await run_account_deletion_worker(executor, stop_event=stop)
    assert stats.claimed_jobs == stats.idle_polls == stats.failed_jobs == 0
    assert executor.calls == 0
