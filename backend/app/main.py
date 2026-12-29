"""FastAPI application entrypoint and factory."""

import asyncio
import re
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.core.config import Settings, get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging
from app.core.realtime import TelemetryBroadcaster
from app.db.session import create_engine_from_settings, create_session_factory, dispose_engine
from app.services.offline_detector import offline_detector_loop

_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage application startup and clean shutdown resources."""
    settings: Settings = app.state.settings
    stop_event = asyncio.Event()
    detector_engine = None
    detector_task: asyncio.Task[None] | None = None

    if settings.enable_offline_detector:
        detector_engine = create_engine_from_settings(settings)
        session_factory = create_session_factory(detector_engine)
        detector_task = asyncio.create_task(
            offline_detector_loop(
                session_factory,
                app.state.broadcaster,
                stop_event,
                check_interval_seconds=settings.offline_check_interval_seconds,
                offline_after_seconds=settings.offline_after_seconds,
            ),
            name="aerofleet-offline-detector",
        )
    app.state.offline_detector_stop = stop_event
    app.state.offline_detector_task = detector_task

    try:
        yield
    finally:
        stop_event.set()
        if detector_task is not None:
            detector_task.cancel()
            with suppress(asyncio.CancelledError):
                await detector_task
        await app.state.broadcaster.close_all()
        if detector_engine is not None:
            await detector_engine.dispose()
        await dispose_engine()


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the AeroFleet FastAPI application instance."""
    resolved_settings = settings if settings is not None else get_settings()
    configure_logging(resolved_settings.log_level)

    docs_enabled = resolved_settings.app_env in {"development", "test"}
    app = FastAPI(
        title=resolved_settings.app_name,
        version="0.1.0",
        debug=resolved_settings.debug,
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    app.state.broadcaster = TelemetryBroadcaster()
    app.state.settings = resolved_settings

    if resolved_settings.cors_allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=resolved_settings.cors_allowed_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=[
                "Content-Type",
                "Authorization",
                "X-Request-ID",
                "X-Drone-API-Key",
                "X-CSRF-Token",
            ],
            expose_headers=["X-Request-ID"],
        )

    @app.middleware("http")
    async def attach_request_id(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        incoming_id = request.headers.get("X-Request-ID")
        if incoming_id and _REQUEST_ID_PATTERN.fullmatch(incoming_id):
            request_id = incoming_id
        else:
            request_id = str(uuid.uuid4())
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response

    register_exception_handlers(app)
    app.include_router(api_router, prefix=resolved_settings.api_v1_prefix)
    return app


app = create_app()
