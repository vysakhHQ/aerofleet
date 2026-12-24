"""Telemetry ORM model with strict coordinate, flight, and battery constraints."""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Double,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    desc,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.drone import Drone


class Telemetry(Base):
    """Append-only drone telemetry sample with distinct recorded_at and received_at timestamps."""

    __tablename__ = "telemetry"
    __table_args__ = (
        CheckConstraint("latitude >= -90 AND latitude <= 90", name="latitude_range"),
        CheckConstraint("longitude >= -180 AND longitude <= 180", name="longitude_range"),
        CheckConstraint("altitude_m >= -500 AND altitude_m <= 20000", name="altitude_range"),
        CheckConstraint(
            "heading_deg IS NULL OR (heading_deg >= 0 AND heading_deg < 360)",
            name="heading_range",
        ),
        CheckConstraint(
            "ground_speed_mps IS NULL OR ground_speed_mps >= 0",
            name="ground_speed_non_negative",
        ),
        CheckConstraint("battery_pct >= 0 AND battery_pct <= 100", name="battery_pct_range"),
        CheckConstraint(
            "battery_voltage_v IS NULL OR battery_voltage_v >= 0",
            name="battery_voltage_non_negative",
        ),
        CheckConstraint(
            "gps_satellites IS NULL OR (gps_satellites >= 0 AND gps_satellites <= 64)",
            name="gps_satellites_range",
        ),
        CheckConstraint(
            "signal_strength_dbm IS NULL OR "
            "(signal_strength_dbm >= -150 AND signal_strength_dbm <= 0)",
            name="signal_strength_range",
        ),
        Index("ix_telemetry_drone_recorded_at", "drone_id", desc("recorded_at")),
        Index("ix_telemetry_drone_received_at", "drone_id", desc("received_at")),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    drone_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("drones.id", ondelete="CASCADE"),
        nullable=False,
    )
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    latitude: Mapped[float] = mapped_column(Double, nullable=False)
    longitude: Mapped[float] = mapped_column(Double, nullable=False)
    altitude_m: Mapped[float] = mapped_column(Double, nullable=False)
    heading_deg: Mapped[float | None] = mapped_column(Double, nullable=True)
    ground_speed_mps: Mapped[float | None] = mapped_column(Double, nullable=True)
    vertical_speed_mps: Mapped[float | None] = mapped_column(Double, nullable=True)
    battery_pct: Mapped[float] = mapped_column(Double, nullable=False)
    battery_voltage_v: Mapped[float | None] = mapped_column(Double, nullable=True)
    flight_mode: Mapped[str | None] = mapped_column(String(40), nullable=True)
    armed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    gps_satellites: Mapped[int | None] = mapped_column(Integer, nullable=True)
    gps_fix_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    signal_strength_dbm: Mapped[int | None] = mapped_column(Integer, nullable=True)

    drone: Mapped["Drone"] = relationship(back_populates="telemetry_records")
