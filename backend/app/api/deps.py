"""Shared FastAPI dependencies for database sessions and authentication."""

import uuid
from collections.abc import Sequence
from typing import Annotated

from fastapi import Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.exceptions import AuthenticationError, AuthorizationError
from app.core.realtime import TelemetryBroadcaster
from app.core.security import extract_api_key_prefix, verify_drone_api_key
from app.db.session import get_db_session
from app.models.drone import Drone, DroneStatus
from app.models.user import UserRole
from app.repositories.drone_repo import DroneRepository
from app.repositories.user_repo import UserRepository

DbSessionDep = Annotated[AsyncSession, Depends(get_db_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]

_INVALID_DRONE_KEY_MSG = "Invalid or missing drone API key."
_AUTHORIZED_OPERATOR_ROLES = frozenset({UserRole.OPERATOR.value, UserRole.ADMIN.value})


async def get_authenticated_drone(
    session: DbSessionDep,
    settings: SettingsDep,
    x_drone_api_key: Annotated[str | None, Header(alias="X-Drone-API-Key")] = None,
) -> Drone:
    """Authenticate a drone request strictly via X-Drone-API-Key in all environments.

    Never bypassed by development operator settings.
    """
    if not x_drone_api_key:
        raise AuthenticationError(_INVALID_DRONE_KEY_MSG)

    prefix = extract_api_key_prefix(x_drone_api_key)
    if prefix is None:
        raise AuthenticationError(_INVALID_DRONE_KEY_MSG)

    drone_repo = DroneRepository(session)
    drone = await drone_repo.get_by_api_key_prefix(prefix)
    if drone is None:
        raise AuthenticationError(_INVALID_DRONE_KEY_MSG)

    pepper = settings.api_key_pepper.get_secret_value()
    if not verify_drone_api_key(x_drone_api_key, drone.api_key_hash, pepper):
        raise AuthenticationError(_INVALID_DRONE_KEY_MSG)

    if drone.api_key_revoked_at is not None or drone.status == DroneStatus.RETIRED.value:
        raise AuthenticationError(_INVALID_DRONE_KEY_MSG)

    return drone


async def resolve_authorized_operator_id(
    session: AsyncSession,
    settings: Settings,
) -> uuid.UUID:
    """Shared Milestone 1–3 operator authorization helper for REST and WebSocket.

    Replaced directly by JWT verification in Milestone 4.
    Disabled by default and rejected at startup in staging/production.
    """
    if settings.app_env not in {"development", "test"} or not settings.enable_dev_operator_context:
        raise AuthenticationError("Authentication required.")

    if not settings.dev_operator_email:
        raise AuthenticationError("Development operator context is misconfigured.")

    user_repo = UserRepository(session)
    user = await user_repo.get_by_email(settings.dev_operator_email)
    if user is None or not user.is_active:
        raise AuthenticationError("Development operator account not found or inactive.")

    if user.role not in _AUTHORIZED_OPERATOR_ROLES:
        raise AuthorizationError("Insufficient role to perform operator actions.")

    return user.id


def is_origin_allowed(origin: str | None, allowed_origins: Sequence[str]) -> bool:
    """Validate browser Origin header on WebSocket upgrades (non-browser clients omit it)."""
    if not origin:
        return True
    normalized = origin.strip().rstrip("/").lower()
    allowed_set = {item.strip().rstrip("/").lower() for item in allowed_origins if item.strip()}
    return normalized in allowed_set


def get_telemetry_broadcaster(request: Request) -> TelemetryBroadcaster:
    """Return the app-scoped in-process TelemetryBroadcaster instance."""
    return request.app.state.broadcaster


async def get_current_operator_id(
    session: DbSessionDep,
    settings: SettingsDep,
) -> uuid.UUID:
    """Resolve the current operator ID for owner-scoped REST routes."""
    return await resolve_authorized_operator_id(session, settings)


AuthenticatedDroneDep = Annotated[Drone, Depends(get_authenticated_drone)]
CurrentOperatorIdDep = Annotated[uuid.UUID, Depends(get_current_operator_id)]
TelemetryBroadcasterDep = Annotated[TelemetryBroadcaster, Depends(get_telemetry_broadcaster)]
