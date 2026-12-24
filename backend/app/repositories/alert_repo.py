"""Alert repository."""

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.alert import Alert, AlertSeverity
from app.models.drone import Drone


class AlertRepository:
    """Database access helpers for drone Alert records."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_for_owner(
        self,
        owner_id: uuid.UUID,
        *,
        drone_id: uuid.UUID | None,
        acknowledged: bool | None,
        severity: AlertSeverity | None,
        limit: int,
        offset: int,
    ) -> tuple[list[Alert], int]:
        conditions = [Drone.owner_id == owner_id]
        if drone_id is not None:
            conditions.append(Alert.drone_id == drone_id)
        if acknowledged is not None:
            conditions.append(Alert.acknowledged.is_(acknowledged))
        if severity is not None:
            conditions.append(Alert.severity == severity.value)

        count_stmt = (
            select(func.count())
            .select_from(Alert)
            .join(Drone, Alert.drone_id == Drone.id)
            .where(*conditions)
        )
        total = int((await self._session.execute(count_stmt)).scalar_one())

        stmt = (
            select(Alert)
            .join(Drone, Alert.drone_id == Drone.id)
            .where(*conditions)
            .order_by(Alert.created_at.desc(), Alert.id.asc())
            .limit(limit)
            .offset(offset)
        )
        items = list((await self._session.execute(stmt)).scalars().all())
        return items, total

    async def get_by_id_for_owner(
        self,
        alert_id: uuid.UUID,
        owner_id: uuid.UUID,
        *,
        for_update: bool = False,
    ) -> Alert | None:
        stmt = (
            select(Alert)
            .join(Drone, Alert.drone_id == Drone.id)
            .where(Alert.id == alert_id, Drone.owner_id == owner_id)
        )
        if for_update:
            stmt = stmt.with_for_update(of=Alert)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_for_drone(
        self,
        drone_id: uuid.UUID,
        *,
        acknowledged: bool | None,
        severity: AlertSeverity | None,
        limit: int,
        offset: int,
    ) -> tuple[list[Alert], int]:
        conditions = [Alert.drone_id == drone_id]
        if acknowledged is not None:
            conditions.append(Alert.acknowledged.is_(acknowledged))
        if severity is not None:
            conditions.append(Alert.severity == severity.value)

        count_stmt = select(func.count()).select_from(Alert).where(*conditions)
        total = int((await self._session.execute(count_stmt)).scalar_one())

        stmt = (
            select(Alert)
            .where(*conditions)
            .order_by(Alert.created_at.desc(), Alert.id.asc())
            .limit(limit)
            .offset(offset)
        )
        items = list((await self._session.execute(stmt)).scalars().all())
        return items, total
