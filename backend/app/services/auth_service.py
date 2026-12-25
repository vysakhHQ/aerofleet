"""Authentication service for registration, credential verification, and session issuance."""

import secrets
from datetime import datetime, timedelta
from functools import lru_cache

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import AuthenticationError, ConflictError
from app.core.security import (
    create_access_token,
    derive_csrf_token,
    hash_password,
    verify_password,
)
from app.models.user import User, UserRole
from app.repositories.user_repo import UserRepository
from app.schemas.auth import LoginRequest, RegisterRequest


@lru_cache(maxsize=1)
def _dummy_password_hash() -> str:
    """Lazy Argon2id hash used to equalize login timing when an email is not found."""
    return hash_password(secrets.token_urlsafe(32))


class AuthService:
    """Handles user signup, Argon2id password verification, and JWT/CSRF session minting."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._user_repo = UserRepository(session)

    async def register_user(self, payload: RegisterRequest) -> User:
        """Create a new active operator account; clients can never pick their own role."""
        existing = await self._user_repo.get_by_email(payload.email)
        if existing is not None:
            raise ConflictError("An account with this email already exists.")

        user = User(
            email=payload.email,
            full_name=payload.full_name,
            password_hash=hash_password(payload.password),
            role=UserRole.OPERATOR.value,
            is_active=True,
        )
        try:
            created = await self._user_repo.add(user)
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ConflictError("An account with this email already exists.") from exc
        return created

    async def authenticate_user(self, payload: LoginRequest) -> User:
        """Verify user email, password, and active status with a generic failure message."""
        user = await self._user_repo.get_by_email(payload.email)
        if user is None:
            verify_password(payload.password, _dummy_password_hash())
            raise AuthenticationError("Invalid email or password.")

        if not verify_password(payload.password, user.password_hash) or not user.is_active:
            raise AuthenticationError("Invalid email or password.")

        return user

    def issue_session(self, user: User) -> tuple[str, str, datetime]:
        """Mint a signed JWT access token and its HMAC-bound CSRF token."""
        secret = self._settings.jwt_secret_key.get_secret_value()
        token, expires_at = create_access_token(
            subject=user.id,
            secret_key=secret,
            algorithm=self._settings.jwt_algorithm,
            expires_delta=timedelta(minutes=self._settings.jwt_access_token_expire_minutes),
        )
        csrf_token = derive_csrf_token(token, secret)
        return token, csrf_token, expires_at
