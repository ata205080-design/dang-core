from __future__ import annotations

import pytest

from dang.lifespan import build_lifespan


class SchedulerFake:
    def __init__(self, name: str, events: list[str]) -> None:
        self.name = name
        self.events = events
        self.running = False

    def start(self) -> None:
        self.events.append(f"{self.name}.start")
        self.running = True

    def shutdown(self, *, wait: bool) -> None:
        assert wait is False
        self.events.append(f"{self.name}.stop")
        self.running = False


class AudioRuntimeFake:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    async def close(self) -> None:
        self.events.append("audio.close")


@pytest.mark.asyncio
async def test_lifespan_preserves_scheduler_order_and_closes_audio() -> None:
    events: list[str] = []
    operation_scheduler = SchedulerFake("operation", events)
    knowledge_scheduler = SchedulerFake("knowledge", events)
    audio_runtime = AudioRuntimeFake(events)

    lifespan = build_lifespan(
        operation_scheduler=operation_scheduler,
        knowledge_scheduler=knowledge_scheduler,
        audio_runtime=audio_runtime,
    )

    async with lifespan(object()):
        assert operation_scheduler.running
        assert knowledge_scheduler.running
        events.append("application.running")

    assert events == [
        "operation.start",
        "knowledge.start",
        "application.running",
        "knowledge.stop",
        "operation.stop",
        "audio.close",
    ]


@pytest.mark.asyncio
async def test_lifespan_supports_disabled_optional_services() -> None:
    lifespan = build_lifespan()

    async with lifespan(object()):
        pass



@pytest.mark.asyncio
async def test_lifespan_closes_managed_redis_client() -> None:
    events: list[str] = []

    class RedisClientFake:
        async def aclose(self) -> None:
            events.append("redis.close")

    lifespan = build_lifespan(managed_redis_client=RedisClientFake())

    async with lifespan(object()):
        events.append("application.running")

    assert events == ["application.running", "redis.close"]
