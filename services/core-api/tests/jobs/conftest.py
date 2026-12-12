"""Shared fixtures for job framework tests."""

from collections.abc import Iterator

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.jobs import registry


@pytest.fixture(autouse=True)
def isolated_registry() -> Iterator[None]:
    """Each test registers kinds and checks into a registry it leaves as found."""
    state = registry.snapshot()
    registry.restore(({}, {}))
    try:
        yield
    finally:
        registry.restore(state)


@pytest.fixture
def sessions(db_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """A session factory like the app's, over the test database."""
    return async_sessionmaker(
        bind=db_engine, class_=AsyncSession, autoflush=False, expire_on_commit=False
    )
