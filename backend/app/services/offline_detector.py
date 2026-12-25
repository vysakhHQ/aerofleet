"""Lifespan-managed asyncio background loop for detecting offline drones."""

import asyncio
import logging
import uuid
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.realtime import TelemetryBroadcaster
from app.models.alert import Alert
from app.services.alert_service import AlertService

logger = logging.getLogger(__name__)


async def run_offline_sweep(
    session_factory: async_sessionmaker[AsyncSession],
    broadcaster: TelemetryBroadcaster,
    *,
    offline_after_seconds: float,
    now: datetime | None = None,
) -> list[tuple[uuid.UUID, Alert]]:
    """Run one offline-detection sweep in a fresh session and broadcast post-commit."""
    async with session_factory() as session:
        try:
            created = await AlertService(session).detect_offline_alerts(
                offline_after_seconds=offline_after_seconds,
                now=now,
            )
        except Exception:
            await session.rollback()
            raise

    for owner_id, alert in created:
        await broadcaster.publish_alert(owner_id, alert)
    return created


async def offline_detector_loop(
    session_factory: async_sessionmaker[AsyncSession],
    broadcaster: TelemetryBroadcaster,
    stop_event: asyncio.Event,
    *,
    check_interval_seconds: float,
    offline_after_seconds: float,
) -> None:
    """Periodically check for offline drones until cancelled or stop_event is set."""
    logger.info(
        "Offline detector started (interval=%.1fs, threshold=%.1fs).",
        check_interval_seconds,
        offline_after_seconds,
    )
    try:
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=check_interval_seconds)
                break
            except TimeoutError:
                pass

            try:
                created = await run_offline_sweep(
                    session_factory,
                    broadcaster,
                    offline_after_seconds=offline_after_seconds,
                )
                if created:
                    logger.info("Offline detector created %d alert(s).", len(created))
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Offline detector sweep failed; will retry on next interval.")
    except asyncio.CancelledError:
        logger.info("Offline detector cancelled.")
        raise
    finally:
        logger.info("Offline detector stopped.")
