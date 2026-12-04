from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.routes import router
from app.core.config import get_settings
from app.core.scheduler import start_scheduler, stop_scheduler
from app.integrations.http_client import integration_http


@asynccontextmanager
async def lifespan(_: FastAPI):
    await integration_http.start()
    start_scheduler()
    try:
        yield
    finally:
        stop_scheduler()
        await integration_http.close()


settings = get_settings()
app = FastAPI(title=settings.app_name, lifespan=lifespan)
app.include_router(router, prefix=settings.api_prefix)
