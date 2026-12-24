"""Telemetry repository."""

import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.telemetry import Telemetry


class TelemetryRepository:
    """Database access helpers for append-only Telemetry samples."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, record: Telemetry) -> Telemetry:
        self._session.add(record)
        await self._session.flush()
        await self._session.refresh(record)
        return record

    async def get_latest_for_drone(self, drone_id: uuid.UUID) -> Telemetry | None:
        stmt = (
            select(Telemetry)
            .where(Telemetry.drone_id == drone_id)
            .order_by(Telemetry.recorded_at.desc(), Telemetry.id.desc())
            .limit(1)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_for_drone(
        self,
        drone_id: uuid.UUID,
        *,
        from_time: datetime | None,
        to_time: datetime | None,
        limit: int,
        offset: int,
    ) -> tuple[list[Telemetry], int]:
        conditions = [Telemetry.drone_id == drone_id]
        if from_time is not None:
            conditions.append(Telemetry.recorded_at >= from_time)
        if to_time is not None:
            conditions.append(Telemetry.recorded_at <= to_time)

        count_stmt = select(func.count()).select_from(Telemetry).where(*conditions)
        total = int((await self._session.execute(count_stmt)).scalar_one())

        stmt = (
            select(Telemetry)
            .where(*conditions)
            .order_by(Telemetry.recorded_at.desc(), Telemetry.id.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list((await self._session.execute(stmt)).scalars().all())
        return items, total
