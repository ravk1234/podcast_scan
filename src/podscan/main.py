import asyncio
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from podscan.assemblyai_client import AssemblyAIClient
from podscan.config import Settings, get_settings
from podscan.db import build_session_factory
from podscan.feed import fetch_feed
from podscan.models import BudgetSetting, MonitorSetting
from podscan.monitoring import monitor_scheduler
from podscan.scans import scan_worker
from podscan.web import router


def create_app(database_url: str | None = None, start_worker: bool = True) -> FastAPI:
    base_settings = get_settings()
    settings = Settings(
        database_url=database_url or base_settings.database_url,
        assemblyai_api_key=base_settings.assemblyai_api_key,
        app_timezone=base_settings.app_timezone,
        scan_poll_seconds=base_settings.scan_poll_seconds,
    )
    factory = build_session_factory(settings.database_url)
    with factory() as session:
        if session.get(BudgetSetting, 1) is None:
            session.add(BudgetSetting(id=1, timezone=settings.app_timezone))
        if session.get(MonitorSetting, 1) is None:
            session.add(MonitorSetting(id=1))
        session.commit()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        tasks = []
        if start_worker and settings.assemblyai_api_key:
            client = AssemblyAIClient(settings.assemblyai_api_key)
            tasks.append(
                asyncio.create_task(scan_worker(factory, client, settings.scan_poll_seconds))
            )
            tasks.append(asyncio.create_task(monitor_scheduler(factory, fetch_feed)))
        yield
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task

    app = FastAPI(title="Podscan", lifespan=lifespan)
    app.state.settings = settings
    app.state.session_factory = factory
    app.mount(
        "/static",
        StaticFiles(directory=Path(__file__).parent / "static"),
        name="static",
    )
    app.include_router(router)
    return app
