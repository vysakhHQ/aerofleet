"""Asynchronous SQLAlchemy engine and session management."""

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import Settings, get_settings


def create_engine_from_settings(settings: Settings) -> AsyncEngine:
    """Create a pooled async PostgreSQL engine from application settings."""
    return create_async_engine(
        settings.database_url,
        echo=settings.db_echo,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_pre_ping=True,
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Create an async session factory bound to the given engine."""
    return async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        autoflush=False,
        expire_on_commit=False,
    )


_default_engine: AsyncEngine | None = None
_default_session_factory: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    """Lazily initialize and return the process-wide async engine."""
    global _default_engine
    if _default_engine is None:
        _default_engine = create_engine_from_settings(get_settings())
    return _default_engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Lazily initialize and return the process-wide async session factory."""
    global _default_session_factory
    if _default_session_factory is None:
        _default_session_factory = create_session_factory(get_engine())
    return _default_session_factory


async def dispose_engine() -> None:
    """Dispose the process-wide engine cleanly on shutdown."""
    global _default_engine, _default_session_factory
    if _default_engine is not None:
        await _default_engine.dispose()
        _default_engine = None
        _default_session_factory = None


async def get_db_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding an AsyncSession with rollback on error."""
    session_factory = get_session_factory()
    async with session_factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
