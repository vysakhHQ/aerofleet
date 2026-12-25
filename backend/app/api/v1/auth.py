"""Authentication endpoints using HttpOnly JWT cookies and HMAC-bound CSRF tokens."""

from datetime import UTC, datetime

import jwt
from fastapi import APIRouter, Depends, Request, Response, status

from app.api.deps import (
    CurrentSessionDep,
    DbSessionDep,
    SettingsDep,
    verify_cookie_csrf,
    verify_state_changing_origin,
)
from app.core.config import Settings
from app.core.security import decode_access_token, derive_csrf_token
from app.schemas.auth import AuthResponse, LoginRequest, RegisterRequest, UserResponse
from app.services.auth_service import AuthService

router = APIRouter(prefix="/auth", tags=["auth"])


def _set_session_cookies(
    response: Response,
    settings: Settings,
    *,
    access_token: str,
    csrf_token: str,
) -> None:
    max_age = settings.jwt_access_token_expire_minutes * 60
    secure = settings.effective_auth_cookie_secure
    path = settings.auth_cookie_path
    domain = settings.auth_cookie_domain

    response.set_cookie(
        key=settings.auth_cookie_name,
        value=access_token,
        max_age=max_age,
        path=path,
        domain=domain,
        secure=secure,
        httponly=True,
        samesite=settings.auth_cookie_samesite,
    )
    response.set_cookie(
        key=settings.csrf_cookie_name,
        value=csrf_token,
        max_age=max_age,
        path=path,
        domain=domain,
        secure=secure,
        httponly=False,
        samesite=settings.auth_cookie_samesite,
    )


def _clear_session_cookies(response: Response, settings: Settings) -> None:
    path = settings.auth_cookie_path
    domain = settings.auth_cookie_domain
    secure = settings.effective_auth_cookie_secure

    response.delete_cookie(
        key=settings.auth_cookie_name,
        path=path,
        domain=domain,
        secure=secure,
        httponly=True,
        samesite=settings.auth_cookie_samesite,
    )
    response.delete_cookie(
        key=settings.csrf_cookie_name,
        path=path,
        domain=domain,
        secure=secure,
        httponly=False,
        samesite=settings.auth_cookie_samesite,
    )


@router.post(
    "/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(verify_state_changing_origin)],
)
async def register(
    payload: RegisterRequest,
    response: Response,
    session: DbSessionDep,
    settings: SettingsDep,
) -> AuthResponse:
    """Register a new operator account and start an HttpOnly cookie session."""
    service = AuthService(session, settings)
    user = await service.register_user(payload)
    access_token, csrf_token, expires_at = service.issue_session(user)
    _set_session_cookies(response, settings, access_token=access_token, csrf_token=csrf_token)
    return AuthResponse(
        user=UserResponse.model_validate(user),
        csrf_token=csrf_token,
        expires_at=expires_at,
    )


@router.post(
    "/login",
    response_model=AuthResponse,
    dependencies=[Depends(verify_state_changing_origin)],
)
async def login(
    payload: LoginRequest,
    response: Response,
    session: DbSessionDep,
    settings: SettingsDep,
) -> AuthResponse:
    """Authenticate an existing active user and set HttpOnly JWT + CSRF cookies."""
    service = AuthService(session, settings)
    user = await service.authenticate_user(payload)
    access_token, csrf_token, expires_at = service.issue_session(user)
    _set_session_cookies(response, settings, access_token=access_token, csrf_token=csrf_token)
    return AuthResponse(
        user=UserResponse.model_validate(user),
        csrf_token=csrf_token,
        expires_at=expires_at,
    )


@router.get("/me", response_model=AuthResponse)
async def get_me(
    response: Response,
    auth_session: CurrentSessionDep,
    settings: SettingsDep,
) -> AuthResponse:
    """Return the authenticated user's profile and session CSRF token (single JWT decode)."""
    secret = settings.jwt_secret_key.get_secret_value()
    csrf_token = derive_csrf_token(auth_session.token, secret)
    remaining_seconds = max(
        0,
        int((auth_session.expires_at - datetime.now(UTC)).total_seconds()),
    )
    response.set_cookie(
        key=settings.csrf_cookie_name,
        value=csrf_token,
        max_age=remaining_seconds,
        path=settings.auth_cookie_path,
        domain=settings.auth_cookie_domain,
        secure=settings.effective_auth_cookie_secure,
        httponly=False,
        samesite=settings.auth_cookie_samesite,
    )
    return AuthResponse(
        user=UserResponse.model_validate(auth_session.user),
        csrf_token=csrf_token,
        expires_at=auth_session.expires_at,
    )


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    dependencies=[Depends(verify_state_changing_origin)],
)
async def logout(
    request: Request,
    settings: SettingsDep,
) -> Response:
    """Clear authentication and CSRF cookies; requires CSRF token if session JWT is valid."""
    access_token = request.cookies.get(settings.auth_cookie_name)
    if access_token:
        has_valid_session = False
        try:
            decode_access_token(
                token=access_token,
                secret_key=settings.jwt_secret_key.get_secret_value(),
                algorithm=settings.jwt_algorithm,
            )
            has_valid_session = True
        except (jwt.PyJWTError, ValueError):
            # Expired or corrupt cookie may still be cleared after passing Origin validation.
            has_valid_session = False
        if has_valid_session:
            verify_cookie_csrf(request, settings, access_token)

    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    _clear_session_cookies(response, settings)
    return response
