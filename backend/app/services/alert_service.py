"""Alert query service."""

import uuid
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError
from app.models.alert import Alert, AlertSeverity
from app.repositories.alert_repo import AlertRepository
from app.repositories.drone_repo import DroneRepository


class AlertService:
    """Handles owner-scoped alert queries and acknowledgement."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._drone_repo = DroneRepository(session)
        self._alert_repo = AlertRepository(session)

    async def list_alerts_for_owner(
        self,
        *,
        owner_id: uuid.UUID,
        drone_id: uuid.UUID | None,
        acknowledged: bool | None,
        severity: AlertSeverity | None,
        limit: int,
        offset: int,
    ) -> tuple[list[Alert], int]:
        return await self._alert_repo.list_for_owner(
            owner_id,
            drone_id=drone_id,
            acknowledged=acknowledged,
            severity=severity,
            limit=limit,
            offset=offset,
        )

    async def acknowledge_alert(
        self,
        *,
        alert_id: uuid.UUID,
        operator_id: uuid.UUID,
    ) -> Alert:
        """Acknowledge an owned alert idempotently.

        If already acknowledged, returns the existing record unchanged so the
        original acknowledged_by and acknowledged_at audit metadata are preserved.
        """
        alert = await self._alert_repo.get_by_id_for_owner(
            alert_id,
            operator_id,
            for_update=True,
        )
        if alert is None:
            raise NotFoundError("Alert not found.")

        if alert.acknowledged:
            return alert

        alert.acknowledged = True
        alert.acknowledged_by = operator_id
        alert.acknowledged_at = datetime.now(UTC)
        await self._session.flush()
        await self._session.commit()
        await self._session.refresh(alert)
        return alert

    async def list_alerts(
        self,
        *,
        drone_id: uuid.UUID,
        owner_id: uuid.UUID,
        acknowledged: bool | None,
        severity: AlertSeverity | None,
        limit: int,
        offset: int,
    ) -> tuple[list[Alert], int]:
        drone = await self._drone_repo.get_by_id_for_owner(drone_id, owner_id)
        if drone is None:
            raise NotFoundError("Drone not found.")
        return await self._alert_repo.list_for_drone(
            drone_id,
            acknowledged=acknowledged,
            severity=severity,
            limit=limit,
            offset=offset,
        )
