"""Requeue: a failed job runs again; every other status is refused."""

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

import pytest
from pydantic import BaseModel
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.jobs import JobEnqueueError, JobRequeueError, enqueue, job_kind, requeue
from app.models.job import (
    STATUS_CANCELLED,
    STATUS_FAILED,
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_SUCCEEDED,
    STATUS_WAITING,
    WAIT_NO_PROVIDER,
    Job,
)

pytestmark = pytest.mark.asyncio

LONG_AGO = datetime(2020, 1, 1, tzinfo=timezone.utc)


class Payload(BaseModel):
    n: int = 0


async def _handler(ctx: Any, payload: Any) -> None:
    return None


@pytest.fixture
def kind() -> str:
    job_kind("test.requeue", payload_model=Payload, priority=30, max_attempts=5)(
        _handler
    )
    return "test.requeue"


async def _job_in(db: AsyncSession, kind: str, status: str, **values: Any) -> UUID:
    """Commit a job of ``kind`` in ``status`` with ``values`` set on its row."""
    job = await enqueue(db, kind, {"n": 1}, user_id=None, dedupe_key=f"k:{status}")
    await db.flush()
    await db.execute(
        update(Job).where(Job.id == job.id).values(status=status, **values)
    )
    await db.commit()
    return job.id


async def test_requeue_resets_a_failed_job(db_session: AsyncSession, kind: str) -> None:
    job_id = await _job_in(
        db_session,
        kind,
        STATUS_FAILED,
        attempts=5,
        reschedules=2,
        run_after=LONG_AGO,
        last_error="boom: it broke",
        finished_at=LONG_AGO,
        locked_by="host:1:aaaaaaaa",
        locked_at=LONG_AGO,
    )
    job = await db_session.get(Job, job_id)
    assert job is not None

    result = await requeue(db_session, job)

    assert result.id == job_id
    assert result.status == STATUS_QUEUED
    assert result.attempts == 0
    assert result.reschedules == 0
    assert result.last_error is None
    assert result.wait_reason is None
    assert result.finished_at is None
    assert result.locked_by is None
    assert result.locked_at is None
    # Due now: run_after moved off its old value to the database's now().
    assert result.run_after.replace(tzinfo=timezone.utc) > LONG_AGO + timedelta(days=1)
    # The kind's own settings and the dedupe key are untouched.
    assert result.max_attempts == 5
    assert result.dedupe_key == f"k:{STATUS_FAILED}"


async def test_requeue_does_not_commit(
    db_session: AsyncSession, kind: str, sessions: async_sessionmaker[AsyncSession]
) -> None:
    job_id = await _job_in(db_session, kind, STATUS_FAILED, attempts=5)
    job = await db_session.get(Job, job_id)
    assert job is not None

    await requeue(db_session, job)
    await db_session.rollback()

    async with sessions() as other:
        row = await other.get(Job, job_id)
        assert row is not None
        assert row.status == STATUS_FAILED
        assert row.attempts == 5


@pytest.mark.parametrize(
    "status",
    [
        STATUS_RUNNING,
        STATUS_SUCCEEDED,
        STATUS_QUEUED,
        STATUS_WAITING,
        STATUS_CANCELLED,
    ],
)
async def test_requeue_refuses_any_other_status(
    db_session: AsyncSession, kind: str, status: str
) -> None:
    extra: dict[str, Any] = (
        {"wait_reason": WAIT_NO_PROVIDER} if status == STATUS_WAITING else {}
    )
    job_id = await _job_in(db_session, kind, status, attempts=2, **extra)
    job = await db_session.get(Job, job_id)
    assert job is not None

    with pytest.raises(JobRequeueError, match=status):
        await requeue(db_session, job)

    await db_session.refresh(job)
    assert job.status == status
    assert job.attempts == 2


async def test_requeue_judges_by_the_committed_status(
    db_session: AsyncSession, kind: str
) -> None:
    """A stale in-memory ``failed`` job that is now running is refused."""
    job_id = await _job_in(db_session, kind, STATUS_FAILED)
    job = await db_session.get(Job, job_id)
    assert job is not None
    await db_session.execute(
        update(Job)
        .where(Job.id == job_id)
        .values(status=STATUS_RUNNING)
        .execution_options(synchronize_session=False)
    )
    assert job.status == STATUS_FAILED  # the session's copy is stale

    with pytest.raises(JobRequeueError):
        await requeue(db_session, job)


async def test_requeue_refuses_a_missing_job(db_session: AsyncSession) -> None:
    ghost = Job(
        id=UUID("00000000-0000-0000-0000-0000000000aa"),
        kind="test.requeue",
        priority=1,
        payload={},
        max_attempts=1,
    )
    with pytest.raises(JobRequeueError, match="does not exist"):
        await requeue(db_session, ghost)


async def test_requeue_error_is_an_enqueue_error() -> None:
    assert issubclass(JobRequeueError, JobEnqueueError)
