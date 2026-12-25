"""Telemetry ingestion and historical query service."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import (
    AuthorizationError,
    DomainValidationError,
    NotFoundError,
)
from app.core.realtime import TelemetryBroadcaster
from app.models.drone import Drone
from app.models.telemetry import Telemetry
from app.repositories.drone_repo import DroneRepository
from app.repositories.telemetry_repo import TelemetryRepository
from app.schemas.telemetry import TelemetryIngestRequest
from app.services.alert_service import AlertService


class TelemetryService:
    """Handles validated telemetry ingestion and owner-scoped queries."""

    def __init__(
        self,
        session: AsyncSession,
        max_future_skew_seconds: int = 300,
        broadcaster: TelemetryBroadcaster | None = None,
        low_battery_pct: float = 25.0,
        critical_battery_pct: float = 10.0,
    ) -> None:
        self._session = session
        self._drone_repo = DroneRepository(session)
        self._telemetry_repo = TelemetryRepository(session)
        self._max_future_skew = timedelta(seconds=max_future_skew_seconds)
        self._broadcaster = broadcaster
        self._low_battery_pct = low_battery_pct
        self._critical_battery_pct = critical_battery_pct

    async def ingest_telemetry(
        self,
        *,
        path_drone_id: uuid.UUID,
        authenticated_drone: Drone,
        payload: TelemetryIngestRequest,
    ) -> Telemetry:
        if authenticated_drone.id != path_drone_id:
            raise AuthorizationError("API key is not authorized for the specified drone.")

        recorded_at_utc = payload.recorded_at.astimezone(UTC)
        now_utc = datetime.now(UTC)
        if recorded_at_utc > now_utc + self._max_future_skew:
            raise DomainValidationError(
                "recorded_at cannot be further in the future than "
                f"{int(self._max_future_skew.total_seconds())} seconds."
            )

        record = Telemetry(
            drone_id=authenticated_drone.id,
            recorded_at=recorded_at_utc,
            # received_at intentionally omitted so PostgreSQL server_default=now() sets it.
            latitude=payload.latitude,
            longitude=payload.longitude,
            altitude_m=payload.altitude_m,
            heading_deg=payload.heading_deg,
            ground_speed_mps=payload.ground_speed_mps,
            vertical_speed_mps=payload.vertical_speed_mps,
            battery_pct=payload.battery_pct,
            battery_voltage_v=payload.battery_voltage_v,
            flight_mode=payload.flight_mode,
            armed=payload.armed,
            gps_satellites=payload.gps_satellites,
            gps_fix_type=payload.gps_fix_type,
            signal_strength_dbm=payload.signal_strength_dbm,
        )
        saved = await self._telemetry_repo.add(record)
        await self._drone_repo.touch_last_seen(authenticated_drone, saved.received_at)
        changed_alerts = await AlertService(self._session).evaluate_telemetry_alerts(
            authenticated_drone,
            saved,
            low_battery_pct=self._low_battery_pct,
            critical_battery_pct=self._critical_battery_pct,
        )
        await self._session.commit()
        if self._broadcaster is not None:
            await self._broadcaster.publish_telemetry(authenticated_drone.owner_id, saved)
            for alert in changed_alerts:
                await self._broadcaster.publish_alert(authenticated_drone.owner_id, alert)
        return saved

    async def list_telemetry(
        self,
        *,
        drone_id: uuid.UUID,
        owner_id: uuid.UUID,
        from_time: datetime | None,
        to_time: datetime | None,
        limit: int,
        offset: int,
    ) -> tuple[list[Telemetry], int]:
        drone = await self._drone_repo.get_by_id_for_owner(drone_id, owner_id)
        if drone is None:
            raise NotFoundError("Drone not found.")

        if from_time is not None and (from_time.tzinfo is None or from_time.utcoffset() is None):
            raise DomainValidationError("from_time must include timezone information.")
        if to_time is not None and (to_time.tzinfo is None or to_time.utcoffset() is None):
            raise DomainValidationError("to_time must include timezone information.")
        if from_time is not None and to_time is not None and from_time > to_time:
            raise DomainValidationError("from_time must be less than or equal to to_time.")

        return await self._telemetry_repo.list_for_drone(
            drone_id,
            from_time=from_time.astimezone(UTC) if from_time is not None else None,
            to_time=to_time.astimezone(UTC) if to_time is not None else None,
            limit=limit,
            offset=offset,
        )

    async def get_latest_telemetry(
        self,
        *,
        drone_id: uuid.UUID,
        owner_id: uuid.UUID,
    ) -> Telemetry:
        drone = await self._drone_repo.get_by_id_for_owner(drone_id, owner_id)
        if drone is None:
            raise NotFoundError("Drone not found.")
        record = await self._telemetry_repo.get_latest_for_drone(drone_id)
        if record is None:
            raise NotFoundError("No telemetry records found for this drone.")
        return record
