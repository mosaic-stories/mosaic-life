"""Database setup and session management."""

from collections.abc import AsyncGenerator
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import Engine, create_engine
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy models."""

    pass


# Module-level cache for session makers
_async_session_maker: async_sessionmaker[AsyncSession] | None = None


def normalize_async_db_url(db_url: str) -> str:
    """Normalize a database URL for SQLAlchemy asyncpg usage."""
    if db_url.startswith("postgresql+psycopg://"):
        async_url = db_url.replace("postgresql+psycopg://", "postgresql+asyncpg://", 1)
    elif db_url.startswith("postgresql://"):
        async_url = db_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    elif db_url.startswith("postgresql+asyncpg://"):
        async_url = db_url
    else:
        raise ValueError(f"Unsupported DB_URL format: {db_url}")

    parts = urlsplit(async_url)
    filtered_query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key != "sslmode"
    ]
    return urlunsplit(
        (
            parts.scheme,
            parts.netloc,
            parts.path,
            urlencode(filtered_query),
            parts.fragment,
        )
    )


# Create sync engine for migrations (Alembic)
def get_sync_engine() -> Engine:
    """Get synchronous SQLAlchemy engine for migrations."""
    settings = get_settings()
    if not settings.db_url:
        raise ValueError("DB_URL not configured")

    # Convert psycopg:// to postgresql:// for sync engine
    db_url = settings.db_url.replace("postgresql+psycopg://", "postgresql://")
    return create_engine(db_url, echo=settings.env == "dev", hide_parameters=True)


# Create async engine for application
def get_async_engine() -> AsyncEngine:
    """Get asynchronous SQLAlchemy engine for application."""
    settings = get_settings()
    if not settings.db_url:
        raise ValueError("DB_URL not configured")

    db_url = normalize_async_db_url(settings.db_url)

    return create_async_engine(db_url, echo=settings.env == "dev", hide_parameters=True)


# Session factories
def get_sync_session_factory() -> sessionmaker[Session]:
    """Get sync session factory for migrations."""
    engine = get_sync_engine()
    return sessionmaker(bind=engine, autocommit=False, autoflush=False)


def get_async_session_factory() -> async_sessionmaker[AsyncSession]:
    """Get async session factory for application.

    This factory is cached at module level to avoid recreating engines.
    """
    global _async_session_maker
    if _async_session_maker is None:
        engine = get_async_engine()
        _async_session_maker = async_sessionmaker(
            bind=engine,
            class_=AsyncSession,
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
        )
    return _async_session_maker


# Dependency for FastAPI
async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency to get database session.

    Usage:
        @router.get("/users")
        async def list_users(db: AsyncSession = Depends(get_db)):
            ...
    """
    async_session = get_async_session_factory()
    async with async_session() as session:
        try:
            yield session
        finally:
            await session.close()


async def get_db_for_background() -> AsyncGenerator[AsyncSession, None]:
    """Get database session for background tasks.

    Unlike get_db, this creates a fresh session not tied to a request.
    Use this for background tasks that run after the response is returned.
    """
    async_session = get_async_session_factory()
    async with async_session() as session:
        try:
            yield session
        finally:
            await session.close()


# Every session, request-scoped or background, records noted world changes at
# commit. The hook listens on the sync Session class under AsyncSession.
from .services.world_changes import install_hooks as _install_world_change_hooks  # noqa: E402

_install_world_change_hooks()
