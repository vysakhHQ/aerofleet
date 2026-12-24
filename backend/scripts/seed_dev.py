"""Development-only script to seed an operator account for Milestone 1 testing.

Refuses to run outside development/test environments and never hardcodes passwords.
"""

import asyncio
import sys
from pathlib import Path

# Ensure `app` is importable when invoked as `python scripts/seed_dev.py` from backend/.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.core.security import hash_password
from app.db.session import create_engine_from_settings, create_session_factory
from app.models.user import User, UserRole
from app.repositories.user_repo import UserRepository


async def seed_dev_operator() -> None:
    settings = get_settings()
    if settings.app_env not in {"development", "test"}:
        raise RuntimeError(
            f"Refusing to seed development operator when APP_ENV={settings.app_env!r}."
        )

    email = settings.dev_seed_operator_email or settings.dev_operator_email
    if not email:
        raise RuntimeError("DEV_SEED_OPERATOR_EMAIL (or DEV_OPERATOR_EMAIL) must be set.")

    password_secret = settings.dev_seed_operator_password
    if password_secret is None or not password_secret.get_secret_value():
        raise RuntimeError("DEV_SEED_OPERATOR_PASSWORD must be set in environment.")

    engine = create_engine_from_settings(settings)
    session_factory = create_session_factory(engine)
    try:
        async with session_factory() as session:
            repo = UserRepository(session)
            existing = await repo.get_by_email(email)
            if existing is not None:
                print(f"Development operator already exists: {existing.email} ({existing.id})")
                return

            user = User(
                email=email,
                full_name=settings.dev_seed_operator_full_name,
                password_hash=hash_password(password_secret.get_secret_value()),
                role=UserRole.OPERATOR.value,
                is_active=True,
            )
            created = await repo.add(user)
            await session.commit()
            print(f"Created development operator: {created.email} ({created.id})")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed_dev_operator())
