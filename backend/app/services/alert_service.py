"""Alert query, acknowledgement, telemetry rule evaluation, and offline detection service."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError
from app.core.realtime import TelemetryBroadcaster
from app.models.alert import Alert, AlertSeverity, AlertType
from app.models.drone import Drone
from app.models.telemetry import Telemetry
from app.repositories.alert_repo import AlertRepository
from app.repositories.drone_repo import DroneRepository


class AlertService:
    """Handles owner-scoped alert queries, acknowledgement, and automated alert transitions."""

    def __init__(
        self,
        session: AsyncSession,
        broadcaster: TelemetryBroadcaster | None = None,
    ) -> None:
        self._session = session
        self._drone_repo = DroneRepository(session)
        self._alert_repo = AlertRepository(session)
        self._broadcaster = broadcaster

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
        if self._broadcaster is not None:
            await self._broadcaster.publish_alert(operator_id, alert)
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

    async def evaluate_telemetry_alerts(
        self,
        drone: Drone,
        telemetry: Telemetry,
        *,
        low_battery_pct: float = 25.0,
        critical_battery_pct: float = 10.0,
    ) -> list[Alert]:
        """Evaluate battery thresholds and offline recovery inside the caller's transaction.

        Never commits; caller commits telemetry + alert transitions atomically and
        broadcasts returned alerts strictly after commit.
        """
        changed: list[Alert] = []

        # 1. Battery rule (single active low_battery alert per drone, warning -> critical).
        battery = telemetry.battery_pct
        if battery >= low_battery_pct:
            active_battery = await self._alert_repo.get_active_by_drone_and_type(
                drone.id,
                AlertType.LOW_BATTERY.value,
                for_update=True,
            )
            if active_battery is not None:
                active_battery.resolved_at = telemetry.received_at
                await self._session.flush()
                changed.append(active_battery)
        else:
            if battery < critical_battery_pct:
                desired_severity = AlertSeverity.CRITICAL.value
                desired_message = (
                    f"Drone '{drone.name}' battery critical at {battery:.1f}% "
                    f"(below {critical_battery_pct:.0f}%)."
                )
            else:
                desired_severity = AlertSeverity.WARNING.value
                desired_message = (
                    f"Drone '{drone.name}' battery low at {battery:.1f}% "
                    f"(below {low_battery_pct:.0f}%)."
                )

            active_battery = await self._alert_repo.get_active_by_drone_and_type(
                drone.id,
                AlertType.LOW_BATTERY.value,
                for_update=True,
            )
            if active_battery is None:
                inserted = await self._alert_repo.insert_active_if_absent(
                    drone_id=drone.id,
                    telemetry_id=telemetry.id,
                    alert_type=AlertType.LOW_BATTERY.value,
                    severity=desired_severity,
                    message=desired_message,
                )
                if inserted is not None:
                    changed.append(inserted)
                else:
                    # Another concurrent writer inserted the active alert; lock to check escalation.
                    active_battery = await self._alert_repo.get_active_by_drone_and_type(
                        drone.id,
                        AlertType.LOW_BATTERY.value,
                        for_update=True,
                    )

            if (
                active_battery is not None
                and desired_severity == AlertSeverity.CRITICAL.value
                and active_battery.severity != AlertSeverity.CRITICAL.value
            ):
                active_battery.severity = AlertSeverity.CRITICAL.value
                active_battery.message = desired_message
                active_battery.telemetry_id = telemetry.id
                await self._session.flush()
                changed.append(active_battery)

        # 2. Offline recovery (preserve acknowledgement fields when resolving).
        active_offline = await self._alert_repo.get_active_by_drone_and_type(
            drone.id,
            AlertType.OFFLINE.value,
            for_update=True,
        )
        if active_offline is not None:
            active_offline.resolved_at = telemetry.received_at
            await self._session.flush()
            changed.append(active_offline)

        return changed

    async def detect_offline_alerts(
        self,
        *,
        offline_after_seconds: float = 15.0,
        now: datetime | None = None,
    ) -> list[tuple[uuid.UUID, Alert]]:
        """Create one active offline alert per non-retired stale drone and commit.

        Uses FOR UPDATE SKIP LOCKED on drones so rows actively ingesting telemetry
        are skipped without blocking or racing into phantom offline alerts.
        """
        reference = now if now is not None else datetime.now(UTC)
        cutoff = reference - timedelta(seconds=offline_after_seconds)
        candidates = await self._drone_repo.list_offline_candidates(
            cutoff,
            for_update=True,
            skip_locked=True,
        )
        if not candidates:
            return []

        created: list[tuple[uuid.UUID, Alert]] = []
        threshold_label = (
            f"{int(offline_after_seconds)}"
            if offline_after_seconds.is_integer()
            else f"{offline_after_seconds:.1f}"
        )
        for drone in candidates:
            alert = await self._alert_repo.insert_active_if_absent(
                drone_id=drone.id,
                telemetry_id=None,
                alert_type=AlertType.OFFLINE.value,
                severity=AlertSeverity.WARNING.value,
                message=(
                    f"Drone '{drone.name}' has not reported telemetry for at least "
                    f"{threshold_label}s."
                ),
            )
            if alert is not None:
                created.append((drone.owner_id, alert))

        await self._session.commit()
        return created
