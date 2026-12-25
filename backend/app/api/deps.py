"""Shared FastAPI dependencies for DB sessions, JWT cookie auth, CSRF, and drone keys."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated
from urllib.parse import urlsplit

import jwt
from fastapi import Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings, normalize_origin
from app.core.exceptions import AuthenticationError, AuthorizationError
from app.core.realtime import TelemetryBroadcaster
from app.core.security import (
    decode_access_token_claims,
    extract_api_key_prefix,
    verify_csrf_token,
    verify_drone_api_key,
)
from app.db.session import get_db_session
from app.models.drone import Drone, DroneStatus
from app.models.user import User, UserRole
from app.repositories.drone_repo import DroneRepository
from app.repositories.user_repo import UserRepository

DbSessionDep = Annotated[AsyncSession, Depends(get_db_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]

_INVALID_DRONE_KEY_MSG = "Invalid or missing drone API key."
_AUTH_REQUIRED_MSG = "Authentication required."
_AUTHORIZED_OPERATOR_ROLES = frozenset({UserRole.OPERATOR.value, UserRole.ADMIN.value})
_UNSAFE_HTTP_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


async def get_authenticated_drone(
    session: DbSessionDep,
    settings: SettingsDep,
    x_drone_api_key: Annotated[str | None, Header(alias="X-Drone-API-Key")] = None,
) -> Drone:
    """Authenticate a drone request strictly via X-Drone-API-Key in all environments."""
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


@dataclass(frozen=True, slots=True)
class AuthenticatedSession:
    """Validated user session paired with its JWT string and expiration timestamp."""

    user: User
    token: str
    expires_at: datetime


async def resolve_authenticated_session(
    session: AsyncSession,
    settings: Settings,
    token: str | None,
) -> AuthenticatedSession:
    """Validate an HttpOnly-cookie JWT once and return the active user with expiry."""
    if not token:
        raise AuthenticationError(_AUTH_REQUIRED_MSG)

    try:
        claims = decode_access_token_claims(
            token=token,
            secret_key=settings.jwt_secret_key.get_secret_value(),
            algorithm=settings.jwt_algorithm,
        )
    except (jwt.PyJWTError, ValueError) as exc:
        raise AuthenticationError("Invalid or expired authentication token.") from exc

    user_repo = UserRepository(session)
    user = await user_repo.get_by_id(claims.subject)
    if user is None or not user.is_active:
        raise AuthenticationError(_AUTH_REQUIRED_MSG)

    return AuthenticatedSession(user=user, token=token, expires_at=claims.expires_at)


async def resolve_authorized_operator_session(
    session: AsyncSession,
    settings: Settings,
    token: str | None,
) -> AuthenticatedSession:
    """Authenticate a JWT cookie and enforce operator/admin role authorization."""
    auth_session = await resolve_authenticated_session(session, settings, token)
    if auth_session.user.role not in _AUTHORIZED_OPERATOR_ROLES:
        raise AuthorizationError("Insufficient role to perform operator actions.")
    return auth_session


async def revalidate_operator_status(session: AsyncSession, operator_id: uuid.UUID) -> None:
    """Re-verify an already-connected operator still exists, is active, and is authorized."""
    user_repo = UserRepository(session)
    user = await user_repo.get_by_id(operator_id)
    if user is None or not user.is_active:
        raise AuthenticationError(_AUTH_REQUIRED_MSG)
    if user.role not in _AUTHORIZED_OPERATOR_ROLES:
        raise AuthorizationError("Insufficient role to perform operator actions.")


def _extract_origin_from_referer(referer: str) -> str | None:
    stripped = referer.strip()
    if not stripped:
        return None
    parts = urlsplit(stripped)
    if parts.scheme not in {"http", "https"} or not parts.netloc or "@" in parts.netloc:
        return None
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}"


def is_origin_allowed(origin: str | None, allowed_origins: Sequence[str]) -> bool:
    """Validate browser Origin header on WebSocket upgrades (non-browser clients omit it).

    An explicitly empty Origin header is rejected.
    """
    if origin is None:
        return True
    normalized = normalize_origin(origin)
    if normalized is None:
        return False
    allowed_set = {norm for item in allowed_origins if (norm := normalize_origin(item)) is not None}
    return normalized in allowed_set


def is_request_origin_allowed(request: Request, allowed_origins: Sequence[str]) -> bool:
    """Validate Origin (or Referer fallback) for state-changing HTTP requests.

    Permits non-browser requests that omit both Origin and Referer headers.
    Allows exact same-origin requests and origins explicitly listed in CORS_ALLOWED_ORIGINS.
    """
    origin_header = request.headers.get("origin")
    if origin_header is not None:
        candidate = normalize_origin(origin_header)
        if candidate is None:
            return False
    else:
        referer_header = request.headers.get("referer")
        if referer_header is None:
            return True
        candidate = _extract_origin_from_referer(referer_header)
        if candidate is None:
            return False

    request_origin = f"{request.url.scheme.lower()}://{request.url.netloc.lower()}"
    if candidate == request_origin:
        return True

    allowed_set = {norm for item in allowed_origins if (norm := normalize_origin(item)) is not None}
    return candidate in allowed_set


def verify_state_changing_origin(request: Request, settings: SettingsDep) -> None:
    """Reject cross-origin state-changing browser requests from disallowed origins."""
    if not is_request_origin_allowed(request, settings.cors_allowed_origins):
        raise AuthorizationError(
            "Request origin is not allowed.",
            code="csrf_origin_denied",
        )


def verify_cookie_csrf(request: Request, settings: Settings, access_token: str) -> None:
    """Enforce Origin check and HMAC-bound X-CSRF-Token verification for cookie auth."""
    if not is_request_origin_allowed(request, settings.cors_allowed_origins):
        raise AuthorizationError(
            "Request origin is not allowed.",
            code="csrf_origin_denied",
        )
    presented = request.headers.get("x-csrf-token")
    secret = settings.jwt_secret_key.get_secret_value()
    if not presented or not verify_csrf_token(presented, access_token, secret):
        raise AuthorizationError(
            "Invalid or missing CSRF token.",
            code="csrf_token_invalid",
        )


def get_telemetry_broadcaster(request: Request) -> TelemetryBroadcaster:
    """Return the app-scoped in-process TelemetryBroadcaster instance."""
    return request.app.state.broadcaster


async def get_current_session(
    request: Request,
    session: DbSessionDep,
    settings: SettingsDep,
) -> AuthenticatedSession:
    """Return the validated active session (user, token, expires_at) from the JWT cookie."""
    token = request.cookies.get(settings.auth_cookie_name)
    return await resolve_authenticated_session(session, settings, token)


async def get_current_operator_id(
    request: Request,
    session: DbSessionDep,
    settings: SettingsDep,
) -> uuid.UUID:
    """Resolve the authorized operator ID from the HttpOnly JWT cookie.

    Enforces role authorization and CSRF protection on state-changing HTTP methods.
    """
    token = request.cookies.get(settings.auth_cookie_name)
    auth_session = await resolve_authorized_operator_session(session, settings, token)
    if request.method in _UNSAFE_HTTP_METHODS:
        verify_cookie_csrf(request, settings, auth_session.token)
    return auth_session.user.id


AuthenticatedDroneDep = Annotated[Drone, Depends(get_authenticated_drone)]
CurrentSessionDep = Annotated[AuthenticatedSession, Depends(get_current_session)]
CurrentOperatorIdDep = Annotated[uuid.UUID, Depends(get_current_operator_id)]
TelemetryBroadcasterDep = Annotated[TelemetryBroadcaster, Depends(get_telemetry_broadcaster)]
