"""Owner-scoped WebSocket endpoint for live fleet telemetry streaming."""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    DbSessionDep,
    SettingsDep,
    is_origin_allowed,
    resolve_authorized_operator_session,
    revalidate_operator_status,
)
from app.core.exceptions import AuthenticationError, AuthorizationError
from app.core.realtime import TelemetryBroadcaster
from app.db.session import get_db_session

logger = logging.getLogger(__name__)
router = APIRouter(tags=["websocket"])


def _utc_now() -> datetime:
    """Return current UTC timestamp (isolated helper for deterministic tests)."""
    return datetime.now(UTC)


@asynccontextmanager
async def _open_revalidation_session(websocket: WebSocket) -> AsyncIterator[AsyncSession]:
    """Open a fresh short-lived DB session respecting FastAPI dependency overrides."""
    provider = websocket.app.dependency_overrides.get(get_db_session, get_db_session)
    agen = provider()
    session = await anext(agen)
    try:
        yield session
    except BaseException:
        await session.rollback()
        raise
    finally:
        await agen.aclose()


@router.websocket("/ws/telemetry")
async def telemetry_websocket(
    websocket: WebSocket,
    session: DbSessionDep,
    settings: SettingsDep,
) -> None:
    """Stream committed telemetry events strictly for the authorized operator's drones.

    Browser-originated connections must match CORS_ALLOWED_ORIGINS and authenticate
    via the HttpOnly JWT session cookie (never via query-string tokens).
    Active connections close with 4401 on JWT expiry or account deactivation/removal,
    and with 4403 if the operator's role is downgraded.
    """
    origin = websocket.headers.get("origin")
    if not is_origin_allowed(origin, settings.cors_allowed_origins):
        logger.warning("Rejected WebSocket upgrade from disallowed origin: %s", origin)
        await websocket.close(code=4403, reason="Origin not allowed")
        return

    token = websocket.cookies.get(settings.auth_cookie_name)
    try:
        auth_session = await resolve_authorized_operator_session(session, settings, token)
        operator_id = auth_session.user.id
        expires_at = auth_session.expires_at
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

    revalidation_interval = settings.ws_revalidation_interval_seconds
    next_revalidation = time.monotonic() + revalidation_interval

    try:
        while True:
            remaining_expiry = (expires_at - _utc_now()).total_seconds()
            if remaining_expiry <= 0:
                logger.info("Closing WebSocket on JWT expiration (owner_id=%s).", operator_id)
                await websocket.close(code=4401, reason="Token expired")
                return

            now_mono = time.monotonic()
            if now_mono >= next_revalidation:
                try:
                    async with _open_revalidation_session(websocket) as reval_session:
                        await revalidate_operator_status(reval_session, operator_id)
                except AuthenticationError:
                    logger.info(
                        "Closing WebSocket after user deactivation/removal (owner_id=%s).",
                        operator_id,
                    )
                    await websocket.close(code=4401, reason="Unauthorized")
                    return
                except AuthorizationError:
                    logger.info(
                        "Closing WebSocket after role downgrade (owner_id=%s).",
                        operator_id,
                    )
                    await websocket.close(code=4403, reason="Forbidden")
                    return
                next_revalidation = time.monotonic() + revalidation_interval
                continue

            wait_timeout = min(remaining_expiry, max(0.0, next_revalidation - now_mono))
            try:
                raw_message = await asyncio.wait_for(
                    websocket.receive_text(),
                    timeout=wait_timeout,
                )
            except TimeoutError:
                continue

            if _utc_now() >= expires_at:
                logger.info("Closing WebSocket on JWT expiration (owner_id=%s).", operator_id)
                await websocket.close(code=4401, reason="Token expired")
                return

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
