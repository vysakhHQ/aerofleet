"""Concurrent five-drone asyncio runner with cooperative graceful shutdown."""

import asyncio
import logging
import signal
import time
from contextlib import suppress

import httpx

from aerofleet_sim.client import TelemetryClient
from aerofleet_sim.config import SimulatorSettings
from aerofleet_sim.flight_model import DroneFlightSimulator
from aerofleet_sim.models import DroneConfig, DroneStats

logger = logging.getLogger(__name__)


def _register_signal_handlers(stop_event: asyncio.Event) -> list[signal.Signals]:
    """Register POSIX signal handlers when supported by the active event loop."""
    loop = asyncio.get_running_loop()
    registered: list[signal.Signals] = []
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
            registered.append(sig)
        except (NotImplementedError, RuntimeError):
            # Windows ProactorEventLoop does not support add_signal_handler;
            # KeyboardInterrupt is handled cleanly in __main__.py.
            pass
    return registered


def _clear_signal_handlers(signals_registered: list[signal.Signals]) -> None:
    if not signals_registered:
        return
    loop = asyncio.get_running_loop()
    for sig in signals_registered:
        with suppress(NotImplementedError, RuntimeError):
            loop.remove_signal_handler(sig)


class FleetSimulator:
    """Orchestrates five concurrent drone simulation tasks over one shared HTTP pool."""

    def __init__(
        self,
        settings: SimulatorSettings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._drones: tuple[DroneConfig, ...] = settings.build_drone_configs()
        self._transport = transport

    async def _run_drone(
        self,
        drone: DroneConfig,
        flight_sim: DroneFlightSimulator,
        client: TelemetryClient,
        stats: DroneStats,
        stop_event: asyncio.Event,
    ) -> None:
        interval = self._settings.sim_interval_seconds
        last_tick = time.monotonic()

        logger.info(
            "[%s] Started (drone_id=%s, mission=%s, interval=%.2fs).",
            drone.name,
            drone.drone_id,
            drone.mission.value,
            interval,
        )

        while not stop_event.is_set():
            tick_start = time.monotonic()
            dt = max(0.05, tick_start - last_tick)
            last_tick = tick_start

            payload = flight_sim.step(dt)
            outcome = await client.send(drone, payload, stop_event=stop_event)
            stats.record(outcome)

            if outcome.succeeded:
                logger.info(
                    "[%s] HTTP %d lat=%.6f lon=%.6f alt=%.1fm bat=%.1f%% mode=%s (%.1fms)",
                    drone.name,
                    outcome.status_code,
                    payload.latitude,
                    payload.longitude,
                    payload.altitude_m,
                    payload.battery_pct,
                    payload.flight_mode,
                    outcome.latency_ms,
                )

            if stop_event.is_set():
                break

            elapsed = time.monotonic() - tick_start
            sleep_for = max(0.0, interval - elapsed)
            if sleep_for > 0:
                with suppress(TimeoutError):
                    await asyncio.wait_for(stop_event.wait(), timeout=sleep_for)

        logger.info(
            "[%s] Stopped (attempted=%d, succeeded=%d, retried=%d, failed_retryable=%d, "
            "failed_non_retryable=%d, avg_latency_ms=%.1f).",
            drone.name,
            stats.attempted,
            stats.succeeded,
            stats.retried,
            stats.failed_retryable,
            stats.failed_non_retryable,
            stats.avg_latency_ms,
        )

    async def _duration_watchdog(self, duration_seconds: float, stop_event: asyncio.Event) -> None:
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=duration_seconds)
        except TimeoutError:
            logger.info("Configured duration (%.1fs) reached; shutting down.", duration_seconds)
            stop_event.set()

    def _log_fleet_summary(self, stats_list: list[DroneStats]) -> None:
        total_attempted = sum(s.attempted for s in stats_list)
        total_succeeded = sum(s.succeeded for s in stats_list)
        total_retried = sum(s.retried for s in stats_list)
        total_retryable_fail = sum(s.failed_retryable for s in stats_list)
        total_non_retryable_fail = sum(s.failed_non_retryable for s in stats_list)
        logger.info(
            "Fleet summary: drones=%d attempted=%d succeeded=%d retried=%d "
            "failed_retryable=%d failed_non_retryable=%d",
            len(stats_list),
            total_attempted,
            total_succeeded,
            total_retried,
            total_retryable_fail,
            total_non_retryable_fail,
        )

    async def run(self, stop_event: asyncio.Event | None = None) -> list[DroneStats]:
        """Run all five drone tasks concurrently until duration expires or cancelled."""
        effective_stop = stop_event if stop_event is not None else asyncio.Event()
        registered_signals = _register_signal_handlers(effective_stop)

        timeout = httpx.Timeout(self._settings.sim_request_timeout_seconds)
        limits = httpx.Limits(max_connections=10, max_keepalive_connections=5)

        stats_list = [DroneStats(name=d.name, drone_id=d.drone_id) for d in self._drones]
        tasks: list[asyncio.Task[None]] = []
        watchdog_task: asyncio.Task[None] | None = None

        try:
            async with httpx.AsyncClient(
                timeout=timeout,
                limits=limits,
                transport=self._transport,
            ) as http_client:
                client = TelemetryClient(
                    http_client,
                    api_base_url=self._settings.sim_api_base_url,
                    api_v1_prefix=self._settings.sim_api_v1_prefix,
                    max_retries=self._settings.sim_max_retries,
                    retry_base_delay_seconds=self._settings.sim_retry_base_delay_seconds,
                    retry_max_delay_seconds=self._settings.sim_retry_max_delay_seconds,
                    seed=self._settings.sim_random_seed,
                )

                for drone, stats in zip(self._drones, stats_list, strict=True):
                    drone_seed = (
                        self._settings.sim_random_seed + drone.index
                        if self._settings.sim_random_seed is not None
                        else None
                    )
                    flight_sim = DroneFlightSimulator(
                        drone,
                        home_lat=self._settings.sim_home_lat,
                        home_lon=self._settings.sim_home_lon,
                        max_radius_m=self._settings.sim_max_radius_m,
                        seed=drone_seed,
                    )
                    tasks.append(
                        asyncio.create_task(
                            self._run_drone(drone, flight_sim, client, stats, effective_stop),
                            name=f"drone-sim-{drone.index}",
                        )
                    )

                if self._settings.sim_duration_seconds > 0:
                    watchdog_task = asyncio.create_task(
                        self._duration_watchdog(
                            self._settings.sim_duration_seconds,
                            effective_stop,
                        ),
                        name="sim-duration-watchdog",
                    )

                results = await asyncio.gather(*tasks, return_exceptions=True)
                for drone, result in zip(self._drones, results, strict=True):
                    if isinstance(result, Exception):
                        logger.error(
                            "[%s] Task terminated with unexpected error: %s",
                            drone.name,
                            result,
                            exc_info=result,
                        )
        except asyncio.CancelledError:
            effective_stop.set()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
        finally:
            if watchdog_task is not None and not watchdog_task.done():
                watchdog_task.cancel()
                with suppress(asyncio.CancelledError):
                    await watchdog_task
            _clear_signal_handlers(registered_signals)
            self._log_fleet_summary(stats_list)

        return stats_list
