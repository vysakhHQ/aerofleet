"""Alert ORM model."""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    desc,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.drone import Drone


class AlertSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class AlertType(StrEnum):
    LOW_BATTERY = "low_battery"
    OFFLINE = "offline"


class Alert(Base):
    """Alert generated for a drone by telemetry rules or offline detection."""

    __tablename__ = "alerts"
    __table_args__ = (
        CheckConstraint(
            "severity IN ('info', 'warning', 'critical')",
            name="severity_valid",
        ),
        CheckConstraint(
            "(acknowledged = false AND acknowledged_at IS NULL) OR "
            "(acknowledged = true AND acknowledged_at IS NOT NULL)",
            name="ack_consistency",
        ),
        Index("ix_alerts_drone_created_at", "drone_id", desc("created_at")),
        Index(
            "ix_alerts_active_drone_severity",
            "drone_id",
            "severity",
            postgresql_where=text("resolved_at IS NULL"),
        ),
        Index(
            "uq_alerts_active_drone_type",
            "drone_id",
            "alert_type",
            unique=True,
            postgresql_where=text("resolved_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    drone_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("drones.id", ondelete="CASCADE"),
        nullable=False,
    )
    telemetry_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("telemetry.id", ondelete="SET NULL"),
        nullable=True,
    )
    alert_type: Mapped[str] = mapped_column(String(50), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    acknowledged: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    acknowledged_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    acknowledged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    drone: Mapped["Drone"] = relationship(back_populates="alerts")
