"""Add partial unique index enforcing one active alert per (drone_id, alert_type).

Revision ID: 0002_active_alert_unique_index
Revises: 0001_initial_schema
Create Date: 2026-12-25 09:20:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0002_active_alert_unique_index"
down_revision: str | Sequence[str] | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "uq_alerts_active_drone_type",
        "alerts",
        ["drone_id", "alert_type"],
        unique=True,
        postgresql_where=sa.text("resolved_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_alerts_active_drone_type",
        table_name="alerts",
        postgresql_where=sa.text("resolved_at IS NULL"),
    )
