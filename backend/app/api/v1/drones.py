"""Drone registration, query, update, and API-key lifecycle endpoints."""

import uuid

from fastapi import APIRouter, Query, Response, status

from app.api.deps import CurrentOperatorIdDep, DbSessionDep, SettingsDep
from app.schemas.common import PaginatedResponse
from app.schemas.drone import (
    DroneCreatedResponse,
    DroneCreateRequest,
    DroneKeyRotatedResponse,
    DroneResponse,
    DroneUpdateRequest,
)
from app.services.drone_service import DroneService

router = APIRouter(prefix="/drones", tags=["drones"])


@router.post(
    "",
    response_model=DroneCreatedResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_drone(
    payload: DroneCreateRequest,
    operator_id: CurrentOperatorIdDep,
    session: DbSessionDep,
    settings: SettingsDep,
) -> DroneCreatedResponse:
    """Register a drone for the current operator and return its API key once."""
    service = DroneService(session, settings.api_key_pepper.get_secret_value())
    drone, generated_key = await service.create_drone(operator_id, payload)
    base = DroneResponse.model_validate(drone)
    return DroneCreatedResponse(**base.model_dump(), api_key=generated_key.plaintext)


@router.get("", response_model=PaginatedResponse[DroneResponse])
async def list_drones(
    operator_id: CurrentOperatorIdDep,
    session: DbSessionDep,
    settings: SettingsDep,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> PaginatedResponse[DroneResponse]:
    """List drones owned by the current operator."""
    service = DroneService(session, settings.api_key_pepper.get_secret_value())
    items, total = await service.list_drones(operator_id, limit=limit, offset=offset)
    return PaginatedResponse[DroneResponse](
        items=[DroneResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{drone_id}", response_model=DroneResponse)
async def get_drone(
    drone_id: uuid.UUID,
    operator_id: CurrentOperatorIdDep,
    session: DbSessionDep,
    settings: SettingsDep,
) -> DroneResponse:
    """Retrieve a single drone owned by the current operator."""
    service = DroneService(session, settings.api_key_pepper.get_secret_value())
    drone = await service.get_owned_drone(drone_id, operator_id)
    return DroneResponse.model_validate(drone)


@router.patch("/{drone_id}", response_model=DroneResponse)
async def update_drone(
    drone_id: uuid.UUID,
    payload: DroneUpdateRequest,
    operator_id: CurrentOperatorIdDep,
    session: DbSessionDep,
    settings: SettingsDep,
) -> DroneResponse:
    """Update metadata or status for an owned drone."""
    service = DroneService(session, settings.api_key_pepper.get_secret_value())
    drone = await service.update_drone(drone_id, operator_id, payload)
    return DroneResponse.model_validate(drone)


@router.post("/{drone_id}/rotate-key", response_model=DroneKeyRotatedResponse)
async def rotate_drone_api_key(
    drone_id: uuid.UUID,
    operator_id: CurrentOperatorIdDep,
    session: DbSessionDep,
    settings: SettingsDep,
) -> DroneKeyRotatedResponse:
    """Replace a drone's API key and return the new plaintext key once."""
    service = DroneService(session, settings.api_key_pepper.get_secret_value())
    drone, generated_key = await service.rotate_api_key(drone_id, operator_id)
    return DroneKeyRotatedResponse(
        drone_id=drone.id,
        api_key=generated_key.plaintext,
        api_key_prefix=drone.api_key_prefix,
        api_key_created_at=drone.api_key_created_at,
    )


@router.post("/{drone_id}/revoke-key", response_model=DroneResponse)
async def revoke_drone_api_key(
    drone_id: uuid.UUID,
    operator_id: CurrentOperatorIdDep,
    session: DbSessionDep,
    settings: SettingsDep,
) -> DroneResponse:
    """Immediately revoke a drone's API key so further telemetry ingestion is rejected."""
    service = DroneService(session, settings.api_key_pepper.get_secret_value())
    drone = await service.revoke_api_key(drone_id, operator_id)
    return DroneResponse.model_validate(drone)


@router.delete(
    "/{drone_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
async def delete_drone(
    drone_id: uuid.UUID,
    operator_id: CurrentOperatorIdDep,
    session: DbSessionDep,
    settings: SettingsDep,
) -> Response:
    """Delete an owned drone and cascade-delete its telemetry and alerts."""
    service = DroneService(session, settings.api_key_pepper.get_secret_value())
    await service.delete_drone(drone_id, operator_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
