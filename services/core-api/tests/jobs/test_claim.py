"""Claim: ordering, per-kind limits, registered kinds and concurrent claims.

Ordering and limits run on either test database. The concurrent cases need
PostgreSQL (``TEST_DATABASE_URL``) and skip without it.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

import pytest
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.jobs import claim_next, job_kind
from app.models.job import STATUS_QUEUED, STATUS_RUNNING, Job

pytestmark = pytest.mark.asyncio

T0 = datetime(2020, 1, 1, tzinfo=timezone.utc)


class Payload(BaseModel):
    n: int = 0


async def _handler(ctx: Any, payload: Any) -> None:
    return None


@pytest.fixture(autouse=True)
def kinds() -> None:
    job_kind("test.page", payload_model=Payload, priority=10)(_handler)
    job_kind("test.bulk", payload_model=Payload, priority=60, max_concurrent=2)(
        _handler
    )


async def _add(
    sessions: async_sessionmaker[AsyncSession],
    kind: str,
    *,
    priority: int,
    run_after: datetime = T0,
    created_at: datetime = T0,
    status: str = STATUS_QUEUED,
    count: int = 1,
) -> list[UUID]:
    async with sessions() as db:
        jobs = [
            Job(
                kind=kind,
                status=status,
                priority=priority,
                payload={"n": i},
                max_attempts=5,
                run_after=run_after,
                created_at=created_at,
                locked_by="other:1:abc" if status == STATUS_RUNNING else None,
                locked_at=T0 if status == STATUS_RUNNING else None,
                attempts=1 if status == STATUS_RUNNING else 0,
            )
            for i in range(count)
        ]
        db.add_all(jobs)
        await db.commit()
        return [job.id for job in jobs]


async def _claim_id(sessions: async_sessionmaker[AsyncSession]) -> UUID | None:
    job = await claim_next("w:1:test", session_factory=sessions)
    return job.id if job else None


async def test_empty_queue_claims_nothing(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    assert await claim_next("w:1:test", session_factory=sessions) is None


async def test_claim_takes_the_lease_and_counts_the_attempt(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    [job_id] = await _add(sessions, "test.page", priority=10)

    job = await claim_next("w:1:test", session_factory=sessions)

    assert job is not None and job.id == job_id
    assert (job.status, job.locked_by, job.attempts) == (STATUS_RUNNING, "w:1:test", 1)
    assert job.locked_at is not None
    async with sessions() as db:
        stored = await db.get(Job, job_id)
        assert stored is not None
        assert (stored.status, stored.locked_by, stored.attempts) == (
            STATUS_RUNNING,
            "w:1:test",
            1,
        )
        assert stored.updated_at.replace(tzinfo=timezone.utc) > T0
    assert await claim_next("w:1:test", session_factory=sessions) is None


async def test_order_is_priority_then_run_after_then_created_at(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    t = [T0 + timedelta(minutes=i) for i in range(4)]
    [low] = await _add(
        sessions, "test.page", priority=50, run_after=t[0], created_at=t[0]
    )
    [late] = await _add(
        sessions, "test.page", priority=10, run_after=t[2], created_at=t[2]
    )
    [newer] = await _add(
        sessions, "test.page", priority=10, run_after=t[1], created_at=t[3]
    )
    [older] = await _add(
        sessions, "test.page", priority=10, run_after=t[1], created_at=t[1]
    )

    claimed = [await _claim_id(sessions) for _ in range(5)]

    assert claimed == [older, newer, late, low, None]


async def test_jobs_not_yet_due_are_not_claimed(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    await _add(
        sessions,
        "test.page",
        priority=10,
        run_after=datetime(2999, 1, 1, tzinfo=timezone.utc),
    )

    assert await _claim_id(sessions) is None


async def test_kinds_not_registered_here_are_not_claimed(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    await _add(sessions, "test.newer_task_only", priority=0)
    [known] = await _add(sessions, "test.page", priority=10)

    assert await _claim_id(sessions) == known
    assert await _claim_id(sessions) is None


async def test_a_kind_at_its_limit_is_skipped_for_another_kind(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    await _add(sessions, "test.bulk", priority=60, status=STATUS_RUNNING, count=2)
    await _add(sessions, "test.bulk", priority=0)  # would win on priority
    [page] = await _add(sessions, "test.page", priority=100)

    assert await _claim_id(sessions) == page
    assert await _claim_id(sessions) is None


async def test_a_kind_below_its_limit_is_claimed(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    await _add(sessions, "test.bulk", priority=60, status=STATUS_RUNNING)
    [bulk] = await _add(sessions, "test.bulk", priority=60)

    assert await _claim_id(sessions) == bulk


async def test_a_member_job_queued_after_bulk_work_runs_next(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    job_kind("test.photo", payload_model=Payload, priority=60)(_handler)
    await _add(sessions, "test.photo", priority=60, count=50)
    later = T0 + timedelta(hours=1)
    [page] = await _add(
        sessions, "test.page", priority=10, run_after=later, created_at=later
    )

    assert await _claim_id(sessions) == page


def _needs_postgres(engine: AsyncEngine) -> None:
    if engine.dialect.name != "postgresql":
        pytest.skip("needs PostgreSQL (TEST_DATABASE_URL) for concurrent claims")


async def test_concurrent_claims_never_return_the_same_job(
    db_engine: AsyncEngine, sessions: async_sessionmaker[AsyncSession]
) -> None:
    _needs_postgres(db_engine)
    ids = await _add(sessions, "test.page", priority=10, count=6)

    claimed = await asyncio.gather(
        *(claim_next(f"w:{i}:test", session_factory=sessions) for i in range(10))
    )

    got = [job.id for job in claimed if job is not None]
    assert sorted(got) == sorted(ids)
    assert len(set(got)) == len(got)
    async with sessions() as db:
        rows = (await db.execute(select(Job))).scalars().all()
    assert {row.locked_by for row in rows} == {
        job.locked_by for job in claimed if job is not None
    }
    assert all(row.attempts == 1 for row in rows)


async def test_two_claims_for_one_job_give_it_to_one(
    db_engine: AsyncEngine, sessions: async_sessionmaker[AsyncSession]
) -> None:
    _needs_postgres(db_engine)
    [job_id] = await _add(sessions, "test.page", priority=10)

    first, second = await asyncio.gather(
        claim_next("w:1:a", session_factory=sessions),
        claim_next("w:2:b", session_factory=sessions),
    )

    winners = [job for job in (first, second) if job is not None]
    assert [job.id for job in winners] == [job_id]


async def test_concurrent_claims_respect_the_kind_limit_exactly(
    db_engine: AsyncEngine, sessions: async_sessionmaker[AsyncSession]
) -> None:
    _needs_postgres(db_engine)
    await _add(sessions, "test.bulk", priority=60, count=5)

    claimed = await asyncio.gather(
        *(claim_next(f"w:{i}:test", session_factory=sessions) for i in range(5))
    )

    assert sum(job is not None for job in claimed) == 2
    async with sessions() as db:
        running = (
            (await db.execute(select(Job).where(Job.status == STATUS_RUNNING)))
            .scalars()
            .all()
        )
    assert len(running) == 2
