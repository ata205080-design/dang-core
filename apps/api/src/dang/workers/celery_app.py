"""Celery application factory for Python-native background execution."""
from __future__ import annotations

from urllib.parse import urlsplit

from celery import Celery


def create_celery_app(*, broker_url: str, app_name: str = "dang") -> Celery:
    """Create a locked-down Celery app; durable business state stays in PostgreSQL."""
    if not isinstance(broker_url, str) or not broker_url.strip():
        raise ValueError("A Redis broker URL is required")
    parsed = urlsplit(broker_url.strip())
    if (
        parsed.scheme not in {"redis", "rediss"}
        or not parsed.hostname
        or parsed.username is None
        or parsed.password is None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Celery broker must be an authenticated Redis URL")
    if parsed.scheme == "redis" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Remote Redis brokers must use TLS (rediss://)")

    app = Celery(app_name, broker=broker_url, backend=None)
    app.conf.update(
        accept_content=["json"],
        task_serializer="json",
        result_serializer="json",
        task_ignore_result=True,
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        task_track_started=True,
        broker_connection_retry_on_startup=True,
        broker_transport_options={"visibility_timeout": 3600},
        task_publish_retry=True,
        task_default_delivery_mode="persistent",
        task_send_sent_event=False,
        worker_send_task_events=False,
    )
    return app
