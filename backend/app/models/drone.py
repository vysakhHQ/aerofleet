"""Drone ORM model."""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.alert import Alert
    from app.models.telemetry import Telemetry
    from app.models.user import User


class DroneStatus(StrEnum):
    OFFLINE = "offline"
    ONLINE = "online"
    IN_FLIGHT = "in_flight"
    MAINTENANCE = "maintenance"
    RETIRED = "retired"


class Drone(Base):
    """Registered drone owned by a user with hashed API-key authentication."""

    __tablename__ = "drones"
    __table_args__ = (
        CheckConstraint(
            "status IN ('offline', 'online', 'in_flight', 'maintenance', 'retired')",
            name="status_valid",
        ),
        UniqueConstraint("owner_id", "name", name="uq_drones_owner_name"),
        Index("ix_drones_owner_id", "owner_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    serial_number: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=DroneStatus.OFFLINE.value,
        server_default=text("'offline'"),
    )
    api_key_prefix: Mapped[str] = mapped_column(String(16), nullable=False, unique=True)
    api_key_hash: Mapped[str] = mapped_column(Text, nullable=False)
    api_key_created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    api_key_revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    owner: Mapped["User"] = relationship(back_populates="drones")
    telemetry_records: Mapped[list["Telemetry"]] = relationship(
        back_populates="drone",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    alerts: Mapped[list["Alert"]] = relationship(
        back_populates="drone",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
