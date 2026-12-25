"""Integration tests for Alembic upgrade/downgrade round-trips on real PostgreSQL."""

import asyncio

from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool


async def test_alembic_upgrade_downgrade_round_trip(alembic_config: Config) -> None:
    url = alembic_config.get_main_option("sqlalchemy.url")
    assert url is not None

    await asyncio.to_thread(command.upgrade, alembic_config, "head")
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            tables_res = await conn.execute(
                text(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"
                )
            )
            tables = {row[0] for row in tables_res.fetchall()}
            assert {"users", "drones", "telemetry", "alerts", "alembic_version"}.issubset(tables)

            idx_res = await conn.execute(
                text("SELECT indexname FROM pg_indexes WHERE schemaname = 'public'")
            )
            indexes = {row[0] for row in idx_res.fetchall()}
            assert {
                "ix_drones_owner_id",
                "ix_telemetry_drone_recorded_at",
                "ix_telemetry_drone_received_at",
                "ix_alerts_drone_created_at",
                "ix_alerts_active_drone_severity",
                "uq_alerts_active_drone_type",
            }.issubset(indexes)

            col_res = await conn.execute(
                text(
                    "SELECT data_type FROM information_schema.columns "
                    "WHERE table_name = 'telemetry' AND column_name = 'id'"
                )
            )
            assert col_res.scalar_one() == "bigint"

        await asyncio.to_thread(command.downgrade, alembic_config, "base")
        async with engine.connect() as conn:
            tables_after = await conn.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            )
            remaining = {row[0] for row in tables_after.fetchall()}
            assert not {"users", "drones", "telemetry", "alerts"}.intersection(remaining)

        await asyncio.to_thread(command.upgrade, alembic_config, "head")
    finally:
        await engine.dispose()
