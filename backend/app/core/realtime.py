"""In-process, owner-scoped WebSocket telemetry and alert broadcaster (single-worker)."""

import asyncio
import logging
import uuid
from typing import Any

from fastapi import WebSocket

from app.models.alert import Alert
from app.models.telemetry import Telemetry
from app.schemas.alert import AlertResponse
from app.schemas.telemetry import TelemetryResponse

logger = logging.getLogger(__name__)


def build_telemetry_event(record: Telemetry) -> dict[str, Any]:
    """Serialize a committed Telemetry record into the WebSocket event envelope."""
    payload = TelemetryResponse.model_validate(record).model_dump(mode="json")
    return {
        "type": "telemetry.updated",
        "drone_id": str(record.drone_id),
        "last_seen_at": payload["received_at"],
        "telemetry": payload,
    }


def build_alert_event(alert: Alert) -> dict[str, Any]:
    """Serialize a committed Alert record into the WebSocket event envelope."""
    payload = AlertResponse.model_validate(alert).model_dump(mode="json")
    return {
        "type": "alert.updated",
        "drone_id": str(alert.drone_id),
        "alert": payload,
    }


class TelemetryBroadcaster:
    """Tracks WebSocket connections keyed by owner_id and fans out live fleet events.

    Single-process only (no external broker). Dead sockets are pruned automatically
    and send failures never abort successful database writes.
    """

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._connections: dict[uuid.UUID, set[WebSocket]] = {}

    async def connect(self, owner_id: uuid.UUID, websocket: WebSocket) -> None:
        """Register an accepted WebSocket connection for the given owner."""
        async with self._lock:
            self._connections.setdefault(owner_id, set()).add(websocket)

    async def disconnect(self, owner_id: uuid.UUID, websocket: WebSocket) -> None:
        """Remove a WebSocket connection for the given owner if present."""
        async with self._lock:
            sockets = self._connections.get(owner_id)
            if sockets is None:
                return
            sockets.discard(websocket)
            if not sockets:
                del self._connections[owner_id]

    async def connection_count(self, owner_id: uuid.UUID | None = None) -> int:
        """Return active socket count (globally or scoped to one owner)."""
        async with self._lock:
            if owner_id is not None:
                return len(self._connections.get(owner_id, ()))
            return sum(len(sockets) for sockets in self._connections.values())

    async def _broadcast(self, owner_id: uuid.UUID, event: dict[str, Any]) -> None:
        async with self._lock:
            targets = list(self._connections.get(owner_id, ()))
        if not targets:
            return

        stale: list[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_json(event)
            except Exception as exc:  # noqa: BLE001 - isolate broken client sockets
                logger.warning(
                    "Dropping broken WebSocket for owner_id=%s (%s).",
                    owner_id,
                    type(exc).__name__,
                )
                stale.append(ws)

        if stale:
            async with self._lock:
                sockets = self._connections.get(owner_id)
                if sockets is not None:
                    for ws in stale:
                        sockets.discard(ws)
                    if not sockets:
                        del self._connections[owner_id]

    async def publish_telemetry(self, owner_id: uuid.UUID, record: Telemetry) -> None:
        """Broadcast a committed telemetry record strictly to its owner's sockets."""
        await self._broadcast(owner_id, build_telemetry_event(record))

    async def publish_alert(self, owner_id: uuid.UUID, alert: Alert) -> None:
        """Broadcast a committed alert transition strictly to its owner's sockets."""
        await self._broadcast(owner_id, build_alert_event(alert))

    async def close_all(self) -> None:
        """Close all active WebSocket connections gracefully during app shutdown."""
        async with self._lock:
            snapshot = [
                (owner_id, list(sockets)) for owner_id, sockets in self._connections.items()
            ]
            self._connections.clear()

        for owner_id, sockets in snapshot:
            for ws in sockets:
                try:
                    await ws.close(code=1001, reason="Server shutting down")
                except Exception as exc:  # noqa: BLE001 - best-effort shutdown close
                    logger.debug(
                        "Ignoring error closing WebSocket for owner_id=%s (%s).",
                        owner_id,
                        type(exc).__name__,
                    )
