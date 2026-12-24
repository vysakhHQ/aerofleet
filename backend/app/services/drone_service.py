"""Drone lifecycle and API-key management service."""

import uuid
from datetime import UTC, datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError
from app.core.security import GeneratedApiKey, generate_drone_api_key
from app.models.drone import Drone, DroneStatus
from app.repositories.drone_repo import DroneRepository
from app.schemas.drone import DroneCreateRequest, DroneUpdateRequest


class DroneService:
    """Coordinates drone registration, ownership checks, updates, and key lifecycle."""

    def __init__(self, session: AsyncSession, api_key_pepper: str) -> None:
        self._session = session
        self._repo = DroneRepository(session)
        self._api_key_pepper = api_key_pepper

    async def create_drone(
        self,
        owner_id: uuid.UUID,
        payload: DroneCreateRequest,
    ) -> tuple[Drone, GeneratedApiKey]:
        generated_key = generate_drone_api_key(self._api_key_pepper)
        now = datetime.now(UTC)
        drone = Drone(
            owner_id=owner_id,
            name=payload.name,
            serial_number=payload.serial_number,
            model=payload.model,
            status=DroneStatus.OFFLINE.value,
            api_key_prefix=generated_key.prefix,
            api_key_hash=generated_key.key_hash,
            api_key_created_at=now,
        )
        try:
            created = await self._repo.add(drone)
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ConflictError("A drone with this serial number or name already exists.") from exc
        return created, generated_key

    async def list_drones(
        self,
        owner_id: uuid.UUID,
        *,
        limit: int,
        offset: int,
    ) -> tuple[list[Drone], int]:
        return await self._repo.list_for_owner(owner_id, limit=limit, offset=offset)

    async def get_owned_drone(self, drone_id: uuid.UUID, owner_id: uuid.UUID) -> Drone:
        drone = await self._repo.get_by_id_for_owner(drone_id, owner_id)
        if drone is None:
            raise NotFoundError("Drone not found.")
        return drone

    async def update_drone(
        self,
        drone_id: uuid.UUID,
        owner_id: uuid.UUID,
        payload: DroneUpdateRequest,
    ) -> Drone:
        drone = await self.get_owned_drone(drone_id, owner_id)
        fields_set = payload.model_fields_set
        if "name" in fields_set and payload.name is not None:
            drone.name = payload.name
        if "model" in fields_set:
            drone.model = payload.model
        if "status" in fields_set and payload.status is not None:
            drone.status = payload.status.value

        try:
            await self._session.flush()
            await self._session.commit()
            await self._session.refresh(drone)
        except IntegrityError as exc:
            await self._session.rollback()
            raise ConflictError("A drone with this name already exists for this operator.") from exc
        return drone

    async def rotate_api_key(
        self,
        drone_id: uuid.UUID,
        owner_id: uuid.UUID,
    ) -> tuple[Drone, GeneratedApiKey]:
        drone = await self.get_owned_drone(drone_id, owner_id)
        generated_key = generate_drone_api_key(self._api_key_pepper)
        drone.api_key_prefix = generated_key.prefix
        drone.api_key_hash = generated_key.key_hash
        drone.api_key_created_at = datetime.now(UTC)
        drone.api_key_revoked_at = None

        await self._session.flush()
        await self._session.commit()
        await self._session.refresh(drone)
        return drone, generated_key

    async def revoke_api_key(self, drone_id: uuid.UUID, owner_id: uuid.UUID) -> Drone:
        drone = await self.get_owned_drone(drone_id, owner_id)
        if drone.api_key_revoked_at is None:
            drone.api_key_revoked_at = datetime.now(UTC)
            await self._session.flush()
            await self._session.commit()
            await self._session.refresh(drone)
        return drone

    async def delete_drone(self, drone_id: uuid.UUID, owner_id: uuid.UUID) -> None:
        drone = await self.get_owned_drone(drone_id, owner_id)
        await self._repo.delete(drone)
        await self._session.commit()
