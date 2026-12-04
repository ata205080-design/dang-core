from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.jobstores.memory import MemoryJobStore

from app.core.config import get_settings


scheduler = AsyncIOScheduler(
    timezone=get_settings().scheduler_timezone,
    jobstores={"default": MemoryJobStore()},
)


def start_scheduler() -> None:
    settings = get_settings()
    if not settings.scheduler_enabled:
        return
    if scheduler.running:
        return
    scheduler.start()


def stop_scheduler() -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)
