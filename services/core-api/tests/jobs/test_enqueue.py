"""Enqueue: payload validation, priority, dedupe and the caller's transaction."""

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

import pytest
from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.jobs import (
    JobEnqueueError,
    UnknownJobKindError,
    enqueue,
    job_kind,
    periodic_job,
)
from app.models.job import STATUS_QUEUED, Job
from app.models.legacy import Legacy
from app.models.user import User

pytestmark = pytest.mark.asyncio


class PagePayload(BaseModel):
    capture_id: UUID
    pages: int = 1


async def _handler(ctx: Any, payload: Any) -> None:
    return None


@pytest.fixture
def kind() -> str:
    job_kind("test.page", payload_model=PagePayload, priority=30, max_attempts=3)(
        _handler
    )
    return "test.page"


def _payload() -> dict[str, Any]:
    return {"capture_id": "00000000-0000-0000-0000-000000000001", "pages": 2}


async def _count(db: AsyncSession) -> int:
    return int((await db.execute(select(func.count()).select_from(Job))).scalar_one())


async def test_enqueue_adds_a_queued_job_without_committing(
    db_session: AsyncSession, kind: str, test_user: User, test_legacy: Legacy
) -> None:
    job = await enqueue(
        db_session, kind, _payload(), user_id=test_user.id, legacy_id=test_legacy.id
    )

    assert job in db_session.new
    assert not db_session.in_nested_transaction()
    await db_session.commit()

    stored = (await db_session.execute(select(Job))).scalar_one()
    assert stored.id == job.id
    assert stored.status == STATUS_QUEUED
    assert (stored.attempts, stored.reschedules, stored.max_attempts) == (0, 0, 3)
    assert stored.payload == {
        "capture_id": "00000000-0000-0000-0000-000000000001",
        "pages": 2,
    }
    assert (stored.user_id, stored.legacy_id) == (test_user.id, test_legacy.id)
    assert stored.run_after is not None
    assert stored.created_at is not None


async def test_priority_defaults_to_the_kind_and_can_be_overridden(
    db_session: AsyncSession, kind: str, test_user: User
) -> None:
    default = await enqueue(db_session, kind, _payload(), user_id=test_user.id)
    override = await enqueue(
        db_session, kind, _payload(), user_id=test_user.id, priority=5
    )
    await db_session.commit()

    rows = {
        row.id: row.priority
        for row in (await db_session.execute(select(Job))).scalars()
    }
    assert rows == {default.id: 30, override.id: 5}


async def test_priority_out_of_range_is_refused(
    db_session: AsyncSession, kind: str, test_user: User
) -> None:
    with pytest.raises(JobEnqueueError):
        await enqueue(
            db_session, kind, _payload(), user_id=test_user.id, priority=40000
        )


async def test_run_after_is_kept(
    db_session: AsyncSession, kind: str, test_user: User
) -> None:
    later = datetime(2030, 1, 1, tzinfo=timezone.utc)
    await enqueue(db_session, kind, _payload(), user_id=test_user.id, run_after=later)
    await db_session.commit()

    stored = (await db_session.execute(select(Job))).scalar_one()
    assert stored.run_after.replace(tzinfo=timezone.utc) == later


@pytest.mark.parametrize("dedupe_key", [None, "capture:1"])
async def test_rolled_back_enqueue_leaves_no_row(
    db_session: AsyncSession, kind: str, test_user: User, dedupe_key: str | None
) -> None:
    await enqueue(
        db_session, kind, _payload(), user_id=test_user.id, dedupe_key=dedupe_key
    )
    await db_session.rollback()

    assert await _count(db_session) == 0


async def test_dedupe_returns_the_first_job(
    db_session: AsyncSession, kind: str, test_user: User
) -> None:
    first = await enqueue(
        db_session, kind, _payload(), user_id=test_user.id, dedupe_key="capture:1"
    )
    # Same transaction: the first row is already in the database.
    again = await enqueue(
        db_session,
        kind,
        {**_payload(), "pages": 9},
        user_id=test_user.id,
        dedupe_key="capture:1",
    )
    await db_session.commit()
    # A later transaction.
    later = await enqueue(
        db_session, kind, _payload(), user_id=test_user.id, dedupe_key="capture:1"
    )
    await db_session.commit()

    assert again.id == first.id
    assert later.id == first.id
    assert await _count(db_session) == 1
    stored = (await db_session.execute(select(Job))).scalar_one()
    assert stored.payload["pages"] == 2


async def test_racing_transactions_on_one_dedupe_key_share_the_job(
    db_engine: AsyncEngine, db_session: AsyncSession, kind: str, test_user: User
) -> None:
    """The second insert waits on the unique index, then returns the first job."""
    if db_engine.dialect.name != "postgresql":
        pytest.skip("needs PostgreSQL (TEST_DATABASE_URL) for concurrent sessions")
    sessions = async_sessionmaker(bind=db_engine, expire_on_commit=False)
    async with sessions() as first_db, sessions() as second_db:
        first = await enqueue(
            first_db, kind, _payload(), user_id=test_user.id, dedupe_key="race"
        )
        await first_db.flush()
        second_task = asyncio.create_task(
            enqueue(
                second_db, kind, _payload(), user_id=test_user.id, dedupe_key="race"
            )
        )
        await asyncio.sleep(0.2)
        assert not second_task.done()  # blocked on the first's uncommitted row
        await first_db.commit()
        second = await asyncio.wait_for(second_task, timeout=5)
        await second_db.commit()

    assert second.id == first.id
    assert await _count(db_session) == 1


async def test_distinct_dedupe_keys_and_unkeyed_jobs_coexist(
    db_session: AsyncSession, kind: str, test_user: User
) -> None:
    await enqueue(db_session, kind, _payload(), user_id=test_user.id, dedupe_key="a")
    await enqueue(db_session, kind, _payload(), user_id=test_user.id, dedupe_key="b")
    await enqueue(db_session, kind, _payload(), user_id=test_user.id)
    await enqueue(db_session, kind, _payload(), user_id=test_user.id)
    await db_session.commit()

    assert await _count(db_session) == 4


async def test_invalid_payload_is_refused_and_adds_nothing(
    db_session: AsyncSession, kind: str, test_user: User
) -> None:
    with pytest.raises(ValidationError):
        await enqueue(
            db_session, kind, {"capture_id": "not-a-uuid"}, user_id=test_user.id
        )

    assert not db_session.new
    await db_session.commit()
    assert await _count(db_session) == 0


async def test_payload_may_be_the_model_instance(
    db_session: AsyncSession, kind: str, test_user: User
) -> None:
    payload = PagePayload(capture_id=UUID(int=7), pages=3)
    job = await enqueue(db_session, kind, payload, user_id=test_user.id)

    assert job.payload == {"capture_id": str(UUID(int=7)), "pages": 3}


async def test_unknown_kind_is_refused(
    db_session: AsyncSession, test_user: User
) -> None:
    with pytest.raises(UnknownJobKindError):
        await enqueue(db_session, "test.unknown", {}, user_id=test_user.id)


async def test_periodic_job_takes_no_user(
    db_session: AsyncSession, test_user: User
) -> None:
    periodic_job("test.sweep", every=timedelta(days=1))(_handler)

    with pytest.raises(JobEnqueueError):
        await enqueue(db_session, "test.sweep", {}, user_id=test_user.id)

    job = await enqueue(
        db_session, "test.sweep", {}, user_id=None, dedupe_key="periodic:test.sweep:x"
    )
    await db_session.commit()
    assert (job.user_id, job.priority, job.payload) == (None, 200, {})
