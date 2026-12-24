"""Initial AeroFleet Milestone 1 schema: users, drones, telemetry, alerts.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-25 00:00:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0001_initial_schema"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("full_name", sa.String(length=120), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column(
            "role",
            sa.String(length=32),
            server_default=sa.text("'operator'"),
            nullable=False,
        ),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "role IN ('admin', 'operator', 'viewer')", name=op.f("ck_users_role_valid")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
    )

    op.create_table(
        "drones",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("serial_number", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=100), nullable=True),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default=sa.text("'offline'"),
            nullable=False,
        ),
        sa.Column("api_key_prefix", sa.String(length=16), nullable=False),
        sa.Column("api_key_hash", sa.Text(), nullable=False),
        sa.Column(
            "api_key_created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("api_key_revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('offline', 'online', 'in_flight', 'maintenance', 'retired')",
            name=op.f("ck_drones_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_drones_owner_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_drones")),
        sa.UniqueConstraint("api_key_prefix", name=op.f("uq_drones_api_key_prefix")),
        sa.UniqueConstraint("owner_id", "name", name="uq_drones_owner_name"),
        sa.UniqueConstraint("serial_number", name=op.f("uq_drones_serial_number")),
    )
    op.create_index("ix_drones_owner_id", "drones", ["owner_id"], unique=False)

    op.create_table(
        "telemetry",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("drone_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("latitude", sa.Double(), nullable=False),
        sa.Column("longitude", sa.Double(), nullable=False),
        sa.Column("altitude_m", sa.Double(), nullable=False),
        sa.Column("heading_deg", sa.Double(), nullable=True),
        sa.Column("ground_speed_mps", sa.Double(), nullable=True),
        sa.Column("vertical_speed_mps", sa.Double(), nullable=True),
        sa.Column("battery_pct", sa.Double(), nullable=False),
        sa.Column("battery_voltage_v", sa.Double(), nullable=True),
        sa.Column("flight_mode", sa.String(length=40), nullable=True),
        sa.Column("armed", sa.Boolean(), nullable=True),
        sa.Column("gps_satellites", sa.Integer(), nullable=True),
        sa.Column("gps_fix_type", sa.String(length=32), nullable=True),
        sa.Column("signal_strength_dbm", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "latitude >= -90 AND latitude <= 90", name=op.f("ck_telemetry_latitude_range")
        ),
        sa.CheckConstraint(
            "longitude >= -180 AND longitude <= 180", name=op.f("ck_telemetry_longitude_range")
        ),
        sa.CheckConstraint(
            "altitude_m >= -500 AND altitude_m <= 20000", name=op.f("ck_telemetry_altitude_range")
        ),
        sa.CheckConstraint(
            "heading_deg IS NULL OR (heading_deg >= 0 AND heading_deg < 360)",
            name=op.f("ck_telemetry_heading_range"),
        ),
        sa.CheckConstraint(
            "ground_speed_mps IS NULL OR ground_speed_mps >= 0",
            name=op.f("ck_telemetry_ground_speed_non_negative"),
        ),
        sa.CheckConstraint(
            "battery_pct >= 0 AND battery_pct <= 100", name=op.f("ck_telemetry_battery_pct_range")
        ),
        sa.CheckConstraint(
            "battery_voltage_v IS NULL OR battery_voltage_v >= 0",
            name=op.f("ck_telemetry_battery_voltage_non_negative"),
        ),
        sa.CheckConstraint(
            "gps_satellites IS NULL OR (gps_satellites >= 0 AND gps_satellites <= 64)",
            name=op.f("ck_telemetry_gps_satellites_range"),
        ),
        sa.CheckConstraint(
            "signal_strength_dbm IS NULL OR (signal_strength_dbm >= -150 AND signal_strength_dbm <= 0)",
            name=op.f("ck_telemetry_signal_strength_range"),
        ),
        sa.ForeignKeyConstraint(
            ["drone_id"],
            ["drones.id"],
            name=op.f("fk_telemetry_drone_id_drones"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_telemetry")),
    )
    op.create_index(
        "ix_telemetry_drone_recorded_at",
        "telemetry",
        ["drone_id", sa.text("recorded_at DESC")],
        unique=False,
    )
    op.create_index(
        "ix_telemetry_drone_received_at",
        "telemetry",
        ["drone_id", sa.text("received_at DESC")],
        unique=False,
    )

    op.create_table(
        "alerts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("drone_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("telemetry_id", sa.BigInteger(), nullable=True),
        sa.Column("alert_type", sa.String(length=50), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column(
            "acknowledged",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("acknowledged_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "severity IN ('info', 'warning', 'critical')",
            name=op.f("ck_alerts_severity_valid"),
        ),
        sa.CheckConstraint(
            "(acknowledged = false AND acknowledged_at IS NULL) OR "
            "(acknowledged = true AND acknowledged_at IS NOT NULL)",
            name=op.f("ck_alerts_ack_consistency"),
        ),
        sa.ForeignKeyConstraint(
            ["acknowledged_by"],
            ["users.id"],
            name=op.f("fk_alerts_acknowledged_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["drone_id"],
            ["drones.id"],
            name=op.f("fk_alerts_drone_id_drones"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["telemetry_id"],
            ["telemetry.id"],
            name=op.f("fk_alerts_telemetry_id_telemetry"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_alerts")),
    )
    op.create_index(
        "ix_alerts_drone_created_at",
        "alerts",
        ["drone_id", sa.text("created_at DESC")],
        unique=False,
    )
    op.create_index(
        "ix_alerts_active_drone_severity",
        "alerts",
        ["drone_id", "severity"],
        unique=False,
        postgresql_where=sa.text("resolved_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_alerts_active_drone_severity",
        table_name="alerts",
        postgresql_where=sa.text("resolved_at IS NULL"),
    )
    op.drop_index("ix_alerts_drone_created_at", table_name="alerts")
    op.drop_table("alerts")

    op.drop_index("ix_telemetry_drone_received_at", table_name="telemetry")
    op.drop_index("ix_telemetry_drone_recorded_at", table_name="telemetry")
    op.drop_table("telemetry")

    op.drop_index("ix_drones_owner_id", table_name="drones")
    op.drop_table("drones")

    op.drop_table("users")
