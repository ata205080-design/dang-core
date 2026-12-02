"""CLI entrypoint for the DANG Celery worker.

Run with: celery -A dang.workers.celery:app worker --loglevel=INFO
The worker is disabled unless DANG_CELERY_ENABLED=true and an authenticated
DANG_CELERY_BROKER_URL is configured.
"""
from __future__ import annotations

from dang.core.config import get_settings
from dang.workers.celery_app import create_celery_app

_settings = get_settings()
if not _settings.dang_celery_enabled:
    raise RuntimeError("Set DANG_CELERY_ENABLED=true to start a DANG worker")

_broker_url = _settings.dang_celery_broker_url.get_secret_value()
_settings.validate_runtime_requirements(require_supabase=False)

app = create_celery_app(broker_url=_broker_url)
