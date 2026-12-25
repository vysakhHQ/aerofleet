"""Drone repository."""

import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.drone import Drone, DroneStatus


class DroneRepository:
    """Database access helpers for Drone records."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, drone: Drone) -> Drone:
        self._session.add(drone)
        await self._session.flush()
        await self._session.refresh(drone)
        return drone

    async def get_by_id_for_owner(self, drone_id: uuid.UUID, owner_id: uuid.UUID) -> Drone | None:
        stmt = select(Drone).where(Drone.id == drone_id, Drone.owner_id == owner_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_api_key_prefix(self, prefix: str) -> Drone | None:
        stmt = select(Drone).where(Drone.api_key_prefix == prefix)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_for_owner(
        self,
        owner_id: uuid.UUID,
        *,
        limit: int,
        offset: int,
    ) -> tuple[list[Drone], int]:
        count_stmt = select(func.count()).select_from(Drone).where(Drone.owner_id == owner_id)
        total = int((await self._session.execute(count_stmt)).scalar_one())

        stmt = (
            select(Drone)
            .where(Drone.owner_id == owner_id)
            .order_by(Drone.created_at.desc(), Drone.id.asc())
            .limit(limit)
            .offset(offset)
        )
        items = list((await self._session.execute(stmt)).scalars().all())
        return items, total

    async def list_offline_candidates(
        self,
        cutoff: datetime,
        *,
        for_update: bool = False,
        skip_locked: bool = False,
    ) -> list[Drone]:
        """Return non-retired drones that have reported previously and are past cutoff."""
        stmt = (
            select(Drone)
            .where(
                Drone.status != DroneStatus.RETIRED.value,
                Drone.last_seen_at.is_not(None),
                Drone.last_seen_at <= cutoff,
            )
            .order_by(Drone.last_seen_at.asc(), Drone.id.asc())
        )
        if for_update:
            stmt = stmt.with_for_update(skip_locked=skip_locked)
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def touch_last_seen(self, drone: Drone, received_at: datetime) -> None:
        drone.last_seen_at = received_at
        await self._session.flush()

    async def delete(self, drone: Drone) -> None:
        await self._session.delete(drone)
        await self._session.flush()
