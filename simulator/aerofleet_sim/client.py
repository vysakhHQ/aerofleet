"""Async HTTP telemetry client with explicit timeouts and bounded exponential backoff."""

import asyncio
import logging
import random
import time

import httpx

from aerofleet_sim.models import DroneConfig, SendOutcome, TelemetryPayload

logger = logging.getLogger(__name__)


def _is_retryable_status(status_code: int) -> bool:
    return status_code == 429 or 500 <= status_code < 600


def _parse_retry_after_seconds(header_value: str | None) -> float | None:
    if not header_value:
        return None
    try:
        parsed = float(header_value.strip())
    except ValueError:
        return None
    return parsed if parsed > 0 else None


class TelemetryClient:
    """Delivers telemetry samples to the AeroFleet REST API with safe retries."""

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        *,
        api_base_url: str,
        api_v1_prefix: str,
        max_retries: int,
        retry_base_delay_seconds: float,
        retry_max_delay_seconds: float,
        seed: int | None = None,
    ) -> None:
        self._http = http_client
        self._base_url = api_base_url.rstrip("/")
        self._prefix = api_v1_prefix.rstrip("/")
        self._max_retries = max_retries
        self._base_delay = retry_base_delay_seconds
        self._max_delay = retry_max_delay_seconds
        self._rng = random.Random(seed)  # noqa: S311 - non-cryptographic retry jitter

    def _endpoint_for(self, drone: DroneConfig) -> str:
        return f"{self._base_url}{self._prefix}/drones/{drone.drone_id}/telemetry"

    def _compute_backoff_delay(self, retry_index: int, retry_after: float | None = None) -> float:
        exp_delay = self._base_delay * (2**retry_index)
        jitter = self._rng.uniform(0.0, self._base_delay * 0.25)
        computed = min(self._max_delay, exp_delay + jitter)
        if retry_after is not None:
            return min(self._max_delay, max(computed, retry_after))
        return computed

    async def _wait_for_retry(self, delay: float, stop_event: asyncio.Event) -> bool:
        """Sleep for backoff delay, returning True early if shutdown is requested."""
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=delay)
            return True
        except TimeoutError:
            return False

    async def send(
        self,
        drone: DroneConfig,
        payload: TelemetryPayload,
        *,
        stop_event: asyncio.Event,
    ) -> SendOutcome:
        """POST one telemetry payload with bounded retries on transient failures only."""
        url = self._endpoint_for(drone)
        body = payload.to_api_dict()
        headers = {"X-Drone-API-Key": drone.api_key.get_secret_value()}

        started = time.perf_counter()
        last_status: int | None = None
        last_error: str | None = None
        retries = 0
        total_attempts = self._max_retries + 1

        for attempt in range(total_attempts):
            retry_after: float | None = None
            try:
                response = await self._http.post(url, json=body, headers=headers)
                last_status = response.status_code

                if 200 <= response.status_code < 300:
                    latency_ms = (time.perf_counter() - started) * 1000.0
                    return SendOutcome(
                        succeeded=True,
                        status_code=response.status_code,
                        attempts=attempt + 1,
                        retries=retries,
                        retryable_failure=False,
                        latency_ms=latency_ms,
                    )

                if not _is_retryable_status(response.status_code):
                    latency_ms = (time.perf_counter() - started) * 1000.0
                    logger.error(
                        "[%s] Non-retryable HTTP %d on telemetry ingest (not retrying).",
                        drone.name,
                        response.status_code,
                    )
                    return SendOutcome(
                        succeeded=False,
                        status_code=response.status_code,
                        attempts=attempt + 1,
                        retries=retries,
                        retryable_failure=False,
                        latency_ms=latency_ms,
                        error_message=f"HTTP {response.status_code}",
                    )

                retry_after = _parse_retry_after_seconds(response.headers.get("Retry-After"))
                last_error = f"HTTP {response.status_code}"
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_status = None
                last_error = type(exc).__name__

            if attempt >= self._max_retries:
                break

            delay = self._compute_backoff_delay(attempt, retry_after=retry_after)
            next_retry = retries + 1
            logger.warning(
                "[%s] Transient error (%s); retry %d/%d in %.2fs.",
                drone.name,
                last_error,
                next_retry,
                self._max_retries,
                delay,
            )
            if await self._wait_for_retry(delay, stop_event):
                latency_ms = (time.perf_counter() - started) * 1000.0
                return SendOutcome(
                    succeeded=False,
                    status_code=last_status,
                    attempts=attempt + 1,
                    retries=retries,
                    retryable_failure=False,
                    latency_ms=latency_ms,
                    error_message="cancelled_during_backoff",
                    cancelled=True,
                )
            retries = next_retry

        latency_ms = (time.perf_counter() - started) * 1000.0
        logger.error(
            "[%s] Exhausted %d retries; last error: %s.",
            drone.name,
            self._max_retries,
            last_error,
        )
        return SendOutcome(
            succeeded=False,
            status_code=last_status,
            attempts=total_attempts,
            retries=retries,
            retryable_failure=True,
            latency_ms=latency_ms,
            error_message=last_error,
        )
