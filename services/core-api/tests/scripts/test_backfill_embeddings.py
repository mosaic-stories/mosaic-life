"""Tests for the embedding backfill script."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from scripts import backfill_embeddings as script


@pytest.mark.asyncio
async def test_backfill_normalizes_async_database_url() -> None:
    engine = MagicMock()
    engine.dispose = AsyncMock()
    session_context = MagicMock()
    session_context.__aenter__ = AsyncMock(return_value=MagicMock())
    session_context.__aexit__ = AsyncMock(return_value=None)
    session_factory = MagicMock(return_value=session_context)

    settings = SimpleNamespace(
        db_url="postgresql+psycopg://user:pass@db.example/core?sslmode=require"
    )

    with (
        patch.object(script, "get_settings", return_value=settings),
        patch.object(
            script, "create_async_engine", return_value=engine
        ) as create_engine,
        patch.object(script, "async_sessionmaker", return_value=session_factory),
        patch.object(script, "get_stories_without_chunks", AsyncMock(return_value=[])),
    ):
        await script.backfill_stories(dry_run=True)

    create_engine.assert_called_once_with(
        "postgresql+asyncpg://user:pass@db.example/core",
        echo=False,
    )
