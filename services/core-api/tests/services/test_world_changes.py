"""World change log recording (world-api-foundation, task group 1)."""

import logging
from uuid import uuid4

import pytest
from prometheus_client import REGISTRY
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.knowledge_graph import KgNode
from app.models.legacy import Legacy
from app.models.person import Person
from app.models.user import User
from app.models.world import WorldChange, WorldHead
from app.services.world_changes import note_change
from tests.world_tripwire import WorldChangeNotNoted


async def _make_legacy(db: AsyncSession, user: User, name: str) -> Legacy:
    person = Person(canonical_name=name)
    db.add(person)
    await db.flush()
    legacy = Legacy(name=name, created_by=user.id, person_id=person.id)
    db.add(legacy)
    await db.commit()
    return legacy


async def _log(db: AsyncSession, legacy: Legacy) -> list[WorldChange]:
    rows = await db.execute(
        select(WorldChange)
        .where(WorldChange.legacy_id == legacy.id)
        .order_by(WorldChange.id)
    )
    return list(rows.scalars())


async def _head(db: AsyncSession, legacy: Legacy) -> int:
    head = await db.get(WorldHead, legacy.id)
    return head.version if head else 0


def _counter(kind: str) -> float:
    return (
        REGISTRY.get_sample_value("core_api_world_changes_total", {"kind": kind}) or 0
    )


@pytest.mark.asyncio
async def test_commit_writes_rows_with_one_version(
    db_session: AsyncSession, test_user: User, test_legacy: Legacy
) -> None:
    ref = uuid4()
    note_change(db_session, test_legacy.id, "claim.confirmed", "claim", ref_id=ref)
    note_change(
        db_session,
        test_legacy.id,
        "state.updated",
        "state",
        ref_key="k",
        audience_user_id=test_user.id,
    )
    # The same change twice in one transaction is recorded once.
    note_change(db_session, test_legacy.id, "claim.confirmed", "claim", ref_id=ref)
    await db_session.commit()

    rows = await _log(db_session, test_legacy)
    assert [(r.version, r.kind, r.ref_type) for r in rows] == [
        (1, "claim.confirmed", "claim"),
        (1, "state.updated", "state"),
    ]
    assert rows[0].ref_id == ref
    assert rows[1].ref_key == "k" and rows[1].audience_user_id == test_user.id
    assert await _head(db_session, test_legacy) == 1

    note_change(db_session, test_legacy.id, "story.updated", "story", ref_id=uuid4())
    await db_session.commit()
    assert [r.version for r in await _log(db_session, test_legacy)] == [1, 1, 2]
    assert await _head(db_session, test_legacy) == 2


@pytest.mark.asyncio
async def test_commit_without_noted_changes_writes_nothing(
    db_session: AsyncSession, test_legacy: Legacy
) -> None:
    await db_session.commit()
    assert await _log(db_session, test_legacy) == []
    assert await _head(db_session, test_legacy) == 0


@pytest.mark.asyncio
async def test_rollback_writes_nothing(
    db_session: AsyncSession, test_legacy: Legacy
) -> None:
    legacy_id = test_legacy.id
    note_change(db_session, legacy_id, "story.updated", "story", ref_id=uuid4())
    await db_session.rollback()
    await db_session.refresh(test_legacy)
    await db_session.commit()  # a later commit must not resurrect the change
    assert await _log(db_session, test_legacy) == []
    assert await _head(db_session, test_legacy) == 0


@pytest.mark.asyncio
async def test_commit_touching_two_legacies_advances_both(
    db_session: AsyncSession, test_user: User, test_legacy: Legacy
) -> None:
    other = await _make_legacy(db_session, test_user, "Other")
    note_change(db_session, test_legacy.id, "story.created", "story", ref_id=uuid4())
    note_change(db_session, test_legacy.id, "story.updated", "story", ref_id=uuid4())
    note_change(db_session, other.id, "story.created", "story", ref_id=uuid4())
    await db_session.commit()

    assert await _head(db_session, test_legacy) == 1
    assert await _head(db_session, other) == 1
    assert len(await _log(db_session, test_legacy)) == 2
    assert len(await _log(db_session, other)) == 1


@pytest.mark.asyncio
async def test_unknown_ref_type_is_refused(
    db_session: AsyncSession, test_legacy: Legacy
) -> None:
    with pytest.raises(ValueError):
        note_change(db_session, test_legacy.id, "x", "bogus")


@pytest.mark.asyncio
async def test_append_increments_counter_and_logs(
    db_session: AsyncSession, test_legacy: Legacy, caplog: pytest.LogCaptureFixture
) -> None:
    before = _counter("claim.proposed")
    note_change(db_session, test_legacy.id, "claim.proposed", "claim", ref_id=uuid4())
    note_change(db_session, test_legacy.id, "claim.proposed", "claim", ref_id=uuid4())
    with caplog.at_level(logging.INFO, logger="app.services.world_changes"):
        await db_session.commit()
    assert _counter("claim.proposed") == before + 2
    record = next(r for r in caplog.records if r.message == "world.changes.appended")
    assert record.legacy_id == str(test_legacy.id)
    assert record.rows == 2 and record.version == 1

    # A rolled-back change counts for nothing.
    note_change(db_session, test_legacy.id, "claim.proposed", "claim", ref_id=uuid4())
    await db_session.rollback()
    assert _counter("claim.proposed") == before + 2


@pytest.mark.asyncio
async def test_tripwire_trips_on_unnoted_change(
    db_session: AsyncSession, test_legacy: Legacy, world_tripwire
) -> None:
    world_tripwire.track(KgNode)
    db_session.add(
        KgNode(legacy_id=test_legacy.id, type="person", name="Rose", name_key="rose")
    )
    with pytest.raises(WorldChangeNotNoted):
        await db_session.commit()
    await db_session.rollback()
    world_tripwire.violations.clear()  # expected here; keeps teardown clean


@pytest.mark.asyncio
async def test_tripwire_satisfied_by_noted_change(
    db_session: AsyncSession, test_legacy: Legacy, world_tripwire
) -> None:
    world_tripwire.track(KgNode)
    node = KgNode(legacy_id=test_legacy.id, type="person", name="Rose", name_key="rose")
    db_session.add(node)
    await db_session.flush()
    note_change(db_session, test_legacy.id, "node.created", "node", ref_id=node.id)
    await db_session.commit()
    assert await _head(db_session, test_legacy) == 1


@pytest.mark.asyncio
async def test_tripwire_ignores_untracked_models(
    db_session: AsyncSession, test_legacy: Legacy, world_tripwire
) -> None:
    db_session.add(
        KgNode(legacy_id=test_legacy.id, type="person", name="Rose", name_key="rose")
    )
    await db_session.commit()
