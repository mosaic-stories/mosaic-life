"""Shared fixtures for model tests."""

from collections.abc import AsyncGenerator

import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


@pytest_asyncio.fixture
async def fk_db(db_session: AsyncSession) -> AsyncGenerator[AsyncSession, None]:
    """`db_session` with SQLite foreign-key enforcement (and so cascades) on.

    The unit-test database is SQLite, where foreign keys are off unless a
    connection turns them on. The pragma is per-connection and is turned off
    again so teardown's ``drop_all`` is not tripped by the circular FKs.
    """
    is_sqlite = db_session.get_bind().dialect.name == "sqlite"
    if is_sqlite:
        await db_session.execute(text("PRAGMA foreign_keys=ON"))
    try:
        yield db_session
    finally:
        await db_session.rollback()
        if is_sqlite:
            await db_session.execute(text("PRAGMA foreign_keys=OFF"))
