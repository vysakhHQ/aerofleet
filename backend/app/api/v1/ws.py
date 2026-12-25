"""Owner-scoped WebSocket endpoint for live fleet telemetry streaming."""

import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.api.deps import (
    DbSessionDep,
    SettingsDep,
    is_origin_allowed,
    resolve_authorized_operator_id,
)
from app.core.exceptions import AuthenticationError, AuthorizationError
from app.core.realtime import TelemetryBroadcaster

logger = logging.getLogger(__name__)
router = APIRouter(tags=["websocket"])


@router.websocket("/ws/telemetry")
async def telemetry_websocket(
    websocket: WebSocket,
    session: DbSessionDep,
    settings: SettingsDep,
) -> None:
    """Stream committed telemetry events strictly for the authorized operator's drones.

    Browser-originated connections must match CORS_ALLOWED_ORIGINS.
    Unauthorized or forbidden handshakes are rejected before accept.
    """
    origin = websocket.headers.get("origin")
    if not is_origin_allowed(origin, settings.cors_allowed_origins):
        logger.warning("Rejected WebSocket upgrade from disallowed origin: %s", origin)
        await websocket.close(code=4403, reason="Origin not allowed")
        return

    try:
        operator_id = await resolve_authorized_operator_id(session, settings)
    except AuthenticationError:
        await websocket.close(code=4401, reason="Unauthorized")
        return
    except AuthorizationError:
        await websocket.close(code=4403, reason="Forbidden")
        return
    finally:
        # Release the DB connection back to the pool before keeping the socket open.
        await session.close()

    broadcaster: TelemetryBroadcaster = websocket.app.state.broadcaster
    await websocket.accept()
    await broadcaster.connect(operator_id, websocket)
    logger.info("WebSocket connected (owner_id=%s).", operator_id)

    try:
        while True:
            raw_message = await websocket.receive_text()
            if len(raw_message) > 4096:
                continue
            try:
                message = json.loads(raw_message)
            except json.JSONDecodeError:
                continue
            if isinstance(message, dict) and message.get("type") == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        pass
    finally:
        await broadcaster.disconnect(operator_id, websocket)
        logger.info("WebSocket disconnected (owner_id=%s).", operator_id)
