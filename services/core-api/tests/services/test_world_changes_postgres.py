"""Concurrent writers on one legacy (PostgreSQL only).

Set ``TEST_DATABASE_URL`` to a throwaway PostgreSQL database; the suite drops
and recreates its ``public`` schema.
"""

import asyncio
import os

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.legacy import Legacy
from app.models.person import Person
from app.models.user import User
from app.services import world_changes
from app.services.world_changes import note_change
from uuid import uuid4

pytestmark = pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL", "").startswith("postgresql"),
    reason="needs TEST_DATABASE_URL pointing at PostgreSQL",
)

WRITERS = 2
COMMITS_PER_WRITER = 25
ROWS_PER_COMMIT = 2

_SNAPSHOT = text(
    """
    SELECT
        (SELECT coalesce(max(version), 0) FROM world_changes WHERE legacy_id = :l),
        (SELECT count(DISTINCT version) FROM world_changes WHERE legacy_id = :l),
        (SELECT coalesce(max(version), 0) FROM world_heads WHERE legacy_id = :l)
    """
)


@pytest.mark.asyncio
async def test_reader_never_sees_a_version_before_all_lower_ones(
    db_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    maker = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)

    async with maker() as setup:
        user = User(
            email="w@example.com",
            google_id="g-w",
            provider="google",
            provider_id="g-w",
            name="W",
            username="w-0001",
        )
        person = Person(canonical_name="Concurrent")
        setup.add_all([user, person])
        await setup.flush()
        legacy = Legacy(name="Concurrent", created_by=user.id, person_id=person.id)
        setup.add(legacy)
        await setup.commit()
        legacy_id = legacy.id

    # Widen the window in which a writer holds the head row before it commits.
    original = world_changes._advance_head

    def slow_advance(session, lid):  # type: ignore[no-untyped-def]
        version = original(session, lid)
        session.execute(text("SELECT pg_sleep(0.005)"))
        return version

    monkeypatch.setattr(world_changes, "_advance_head", slow_advance)

    async def writer() -> None:
        for _ in range(COMMITS_PER_WRITER):
            async with maker() as session:
                for _ in range(ROWS_PER_COMMIT):
                    note_change(
                        session, legacy_id, "story.updated", "story", ref_id=uuid4()
                    )
                await asyncio.sleep(0)
                await session.commit()

    observations: list[tuple[int, int, int]] = []
    done = asyncio.Event()

    async def reader() -> None:
        while not done.is_set():
            async with maker() as session:
                row = (await session.execute(_SNAPSHOT, {"l": legacy_id})).one()
                observations.append((row[0], row[1], row[2]))
            await asyncio.sleep(0.001)

    reader_task = asyncio.create_task(reader())
    await asyncio.gather(*(writer() for _ in range(WRITERS)))
    done.set()
    await reader_task

    total = WRITERS * COMMITS_PER_WRITER
    assert len(observations) > 1
    for highest, distinct, head in observations:
        # Every version up to the highest visible one is present, and the head
        # is never behind the rows.
        assert distinct == highest
        assert head == highest

    async with maker() as session:
        row = (await session.execute(_SNAPSHOT, {"l": legacy_id})).one()
        assert tuple(row) == (total, total, total)
        count = (
            await session.execute(
                text("SELECT count(*) FROM world_changes WHERE legacy_id = :l"),
                {"l": legacy_id},
            )
        ).scalar_one()
        assert count == total * ROWS_PER_COMMIT
