"""Health and readiness probe endpoints."""

import logging

from fastapi import APIRouter
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.api.deps import DbSessionDep, SettingsDep
from app.core.exceptions import ServiceUnavailableError
from app.schemas.common import HealthResponse, ReadinessResponse

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def liveness_check(settings: SettingsDep) -> HealthResponse:
    """Return service liveness metadata without hitting external dependencies."""
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        environment=settings.app_env,
    )


@router.get("/health/ready", response_model=ReadinessResponse)
async def readiness_check(session: DbSessionDep) -> ReadinessResponse:
    """Verify PostgreSQL connectivity for readiness probing."""
    try:
        await session.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        logger.warning("Database readiness check failed: %s", exc)
        raise ServiceUnavailableError("Database is unavailable.") from exc
    return ReadinessResponse(status="ok", database="connected")
