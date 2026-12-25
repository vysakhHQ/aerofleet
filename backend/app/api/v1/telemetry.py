"""Telemetry ingestion and historical query endpoints."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Query, status

from app.api.deps import (
    AuthenticatedDroneDep,
    CurrentOperatorIdDep,
    DbSessionDep,
    SettingsDep,
    TelemetryBroadcasterDep,
)
from app.schemas.common import PaginatedResponse
from app.schemas.telemetry import TelemetryIngestRequest, TelemetryResponse
from app.services.telemetry_service import TelemetryService

router = APIRouter(prefix="/drones/{drone_id}/telemetry", tags=["telemetry"])


@router.post(
    "",
    response_model=TelemetryResponse,
    status_code=status.HTTP_201_CREATED,
)
async def ingest_telemetry(
    drone_id: uuid.UUID,
    payload: TelemetryIngestRequest,
    authenticated_drone: AuthenticatedDroneDep,
    session: DbSessionDep,
    settings: SettingsDep,
    broadcaster: TelemetryBroadcasterDep,
) -> TelemetryResponse:
    """Ingest a telemetry sample authenticated via X-Drone-API-Key."""
    service = TelemetryService(
        session,
        max_future_skew_seconds=settings.telemetry_max_future_skew_seconds,
        broadcaster=broadcaster,
        low_battery_pct=settings.alert_low_battery_pct,
        critical_battery_pct=settings.alert_critical_battery_pct,
    )
    record = await service.ingest_telemetry(
        path_drone_id=drone_id,
        authenticated_drone=authenticated_drone,
        payload=payload,
    )
    return TelemetryResponse.model_validate(record)


@router.get("", response_model=PaginatedResponse[TelemetryResponse])
async def list_telemetry(
    drone_id: uuid.UUID,
    operator_id: CurrentOperatorIdDep,
    session: DbSessionDep,
    settings: SettingsDep,
    from_time: datetime | None = Query(default=None),
    to_time: datetime | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> PaginatedResponse[TelemetryResponse]:
    """Query historical telemetry records for an owned drone."""
    service = TelemetryService(
        session,
        max_future_skew_seconds=settings.telemetry_max_future_skew_seconds,
    )
    items, total = await service.list_telemetry(
        drone_id=drone_id,
        owner_id=operator_id,
        from_time=from_time,
        to_time=to_time,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse[TelemetryResponse](
        items=[TelemetryResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/latest", response_model=TelemetryResponse)
async def get_latest_telemetry(
    drone_id: uuid.UUID,
    operator_id: CurrentOperatorIdDep,
    session: DbSessionDep,
    settings: SettingsDep,
) -> TelemetryResponse:
    """Fetch the most recent telemetry sample for an owned drone."""
    service = TelemetryService(
        session,
        max_future_skew_seconds=settings.telemetry_max_future_skew_seconds,
    )
    record = await service.get_latest_telemetry(drone_id=drone_id, owner_id=operator_id)
    return TelemetryResponse.model_validate(record)
