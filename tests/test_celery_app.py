from __future__ import annotations

import pytest

from dang.workers.celery_app import create_celery_app


def test_celery_app_uses_json_and_late_acknowledgement() -> None:
    app = create_celery_app(
        broker_url="rediss://dang-worker:secret@redis.example.test:6380/0"
    )

    assert app.conf.accept_content == ["json"]
    assert app.conf.task_serializer == "json"
    assert app.conf.result_serializer == "json"
    assert app.conf.task_acks_late is True
    assert app.conf.task_reject_on_worker_lost is True
    assert app.conf.worker_prefetch_multiplier == 1
    assert app.conf.task_ignore_result is True


@pytest.mark.parametrize(
    "broker_url",
    [
        "",
        "https://redis.example.test",
        "redis://redis.example.test:6379/0",
        "rediss://redis.example.test:6380/0",
        "rediss://user:pass@redis.example.test:6380/0?unsafe=true",
    ],
)
def test_celery_app_rejects_unauthenticated_or_unsafe_broker_urls(
    broker_url: str,
) -> None:
    with pytest.raises(ValueError):
        create_celery_app(broker_url=broker_url)


def test_celery_app_allows_authenticated_local_development_redis() -> None:
    app = create_celery_app(broker_url="redis://dang-worker:secret@127.0.0.1:6379/0")

    assert app.conf.broker_url.startswith("redis://")
