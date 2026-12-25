"""Alert query and acknowledgement endpoints."""

import uuid

from fastapi import APIRouter, Query

from app.api.deps import CurrentOperatorIdDep, DbSessionDep, TelemetryBroadcasterDep
from app.models.alert import AlertSeverity
from app.schemas.alert import AlertResponse
from app.schemas.common import PaginatedResponse
from app.services.alert_service import AlertService

router = APIRouter(prefix="/alerts", tags=["alerts"])
drone_alerts_router = APIRouter(prefix="/drones/{drone_id}/alerts", tags=["alerts"])


@router.get("", response_model=PaginatedResponse[AlertResponse])
async def list_owner_alerts(
    operator_id: CurrentOperatorIdDep,
    session: DbSessionDep,
    drone_id: uuid.UUID | None = Query(default=None),
    acknowledged: bool | None = Query(default=None),
    severity: AlertSeverity | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> PaginatedResponse[AlertResponse]:
    """List alerts across the current operator's drones with optional filters."""
    service = AlertService(session)
    items, total = await service.list_alerts_for_owner(
        owner_id=operator_id,
        drone_id=drone_id,
        acknowledged=acknowledged,
        severity=severity,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse[AlertResponse](
        items=[AlertResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.patch("/{alert_id}/acknowledge", response_model=AlertResponse)
async def acknowledge_alert(
    alert_id: uuid.UUID,
    operator_id: CurrentOperatorIdDep,
    session: DbSessionDep,
    broadcaster: TelemetryBroadcasterDep,
) -> AlertResponse:
    """Acknowledge an owned alert idempotently, preserving initial audit metadata."""
    service = AlertService(session, broadcaster=broadcaster)
    alert = await service.acknowledge_alert(alert_id=alert_id, operator_id=operator_id)
    return AlertResponse.model_validate(alert)


@drone_alerts_router.get("", response_model=PaginatedResponse[AlertResponse])
async def list_drone_alerts(
    drone_id: uuid.UUID,
    operator_id: CurrentOperatorIdDep,
    session: DbSessionDep,
    acknowledged: bool | None = Query(default=None),
    severity: AlertSeverity | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> PaginatedResponse[AlertResponse]:
    """List alerts for a specific owned drone with optional filters."""
    service = AlertService(session)
    items, total = await service.list_alerts(
        drone_id=drone_id,
        owner_id=operator_id,
        acknowledged=acknowledged,
        severity=severity,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse[AlertResponse](
        items=[AlertResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )
