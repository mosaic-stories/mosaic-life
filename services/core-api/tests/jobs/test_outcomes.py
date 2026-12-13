"""Outcomes: each transition, backoff, attempts, limits, hooks and the lease."""

import random
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

import pytest
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.jobs import (
    JobContext,
    LeaseLostError,
    Outcome,
    OutcomeRefusedError,
    RescheduleJob,
    get_kind,
    job_kind,
    register_provider_check,
)
from app.jobs import outcomes
from app.models.job import (
    LAST_ERROR_MAX_LENGTH,
    STATUS_FAILED,
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_SUCCEEDED,
    STATUS_WAITING,
    WAIT_NO_PROVIDER,
    Job,
)

pytestmark = pytest.mark.asyncio

WORKER = "host:1:aaaaaaaa"
OTHER = "host:2:bbbbbbbb"
T0 = datetime(2020, 1, 1, tzinfo=timezone.utc)
FIXED = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)

Sessions = async_sessionmaker[AsyncSession]


class Payload(BaseModel):
    n: int = 0


async def _handler(ctx: Any, payload: Any) -> None:
    return None


class Hooks:
    """Records hook calls; can write a marker row and then raise."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, int]] = []
        self.marker: UUID | None = None
        self.raise_after_write = False

    def hook(self, name: str) -> Any:
        async def run(db: AsyncSession, job: Job) -> None:
            self.calls.append((name, job.status, job.attempts))
            if self.marker is not None:
                await db.execute(
                    update(Job)
                    .where(Job.id == self.marker)
                    .values(last_error=f"{name} saw {job.status}")
                )
            if self.raise_after_write:
                raise RuntimeError("hook broke")

        return run


@pytest.fixture
def hooks() -> Hooks:
    recorder = Hooks()

    async def available() -> bool:
        return True

    register_provider_check("test.provider", available)
    job_kind(
        "test.read",
        payload_model=Payload,
        max_attempts=3,
        max_reschedules=2,
        needs_provider="test.provider",
        on_waiting=recorder.hook("on_waiting"),
        on_failed=recorder.hook("on_failed"),
    )(_handler)
    job_kind("test.plain", payload_model=Payload, max_attempts=3)(_handler)
    return recorder


async def _running(
    sessions: Sessions,
    kind: str = "test.read",
    *,
    attempts: int = 1,
    reschedules: int = 0,
    status: str = STATUS_RUNNING,
    locked_by: str | None = WORKER,
) -> UUID:
    async with sessions() as db:
        job = Job(
            kind=kind,
            status=status,
            priority=10,
            payload={"n": 0},
            attempts=attempts,
            max_attempts=3,
            reschedules=reschedules,
            run_after=T0,
            locked_by=locked_by,
            locked_at=T0 if locked_by else None,
            created_at=T0,
            updated_at=T0,
        )
        db.add(job)
        await db.commit()
        return job.id


async def _get(sessions: Sessions, job_id: UUID) -> Job:
    async with sessions() as db:
        job = await db.get(Job, job_id)
        assert job is not None
        return job


def _utc(value: datetime | None) -> datetime:
    """A stored time as aware UTC (SQLite returns it naive)."""
    assert value is not None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


class MidJitter(random.Random):
    """No jitter: ``uniform`` returns the midpoint."""

    def uniform(self, a: float, b: float) -> float:
        return (a + b) / 2


# --- backoff -----------------------------------------------------------------


def test_backoff_doubles_from_30_seconds_and_caps_at_30_minutes() -> None:
    rng = MidJitter()
    schedule = [
        backoff.total_seconds()
        for backoff in (outcomes.backoff_delay(n, rng) for n in range(1, 10))
    ]
    assert schedule == [30, 60, 120, 240, 480, 960, 1800, 1800, 1800]
    assert outcomes.backoff_delay(10_000, rng).total_seconds() == 1800


def test_backoff_jitter_is_within_20_percent_and_seeded() -> None:
    first = [outcomes.backoff_delay(n, random.Random(7)) for n in range(1, 9)]
    again = [outcomes.backoff_delay(n, random.Random(7)) for n in range(1, 9)]
    assert first == again
    for n, delay in enumerate(first, start=1):
        base = min(30 * 2 ** (n - 1), 1800)
        assert 0.8 * base <= delay.total_seconds() <= 1.2 * base


# --- transitions --------------------------------------------------------------


async def test_succeed(sessions: Sessions, hooks: Hooks) -> None:
    job_id = await _running(sessions)

    assert await outcomes.succeed(job_id, WORKER, session_factory=sessions) == (
        Outcome.SUCCEEDED
    )

    job = await _get(sessions, job_id)
    assert (job.status, job.locked_by, job.locked_at) == (STATUS_SUCCEEDED, None, None)
    assert job.finished_at is not None
    assert _utc(job.updated_at) != T0
    assert hooks.calls == []


async def test_fail_runs_on_failed(sessions: Sessions, hooks: Hooks) -> None:
    job_id = await _running(sessions)

    outcome = await outcomes.fail(
        job_id,
        WORKER,
        "PermanentJobError",
        "image could not be decoded",
        session_factory=sessions,
    )

    assert outcome is Outcome.FAILED
    job = await _get(sessions, job_id)
    assert (job.status, job.locked_by) == (STATUS_FAILED, None)
    assert job.last_error == "PermanentJobError: image could not be decoded"
    assert job.finished_at is not None
    assert hooks.calls == [("on_failed", STATUS_FAILED, 1)]


async def test_last_error_is_truncated(sessions: Sessions, hooks: Hooks) -> None:
    job_id = await _running(sessions)

    await outcomes.fail(job_id, WORKER, "boom", "x" * 5000, session_factory=sessions)

    job = await _get(sessions, job_id)
    assert job.last_error is not None
    assert len(job.last_error) == LAST_ERROR_MAX_LENGTH
    assert job.last_error.startswith("boom: xxx")


async def test_retry_requeues_after_the_backoff(
    sessions: Sessions, hooks: Hooks
) -> None:
    for attempts in (1, 2):
        job_id = await _running(sessions, attempts=attempts)

        outcome = await outcomes.retry(
            job_id,
            WORKER,
            "ThrottlingException",
            "slow down",
            session_factory=sessions,
            clock=lambda: FIXED,
            rng=random.Random(3),
        )

        assert outcome is Outcome.RETRIED
        job = await _get(sessions, job_id)
        expected = FIXED + outcomes.backoff_delay(attempts, random.Random(3))
        assert _utc(job.run_after) == expected
        assert (job.status, job.locked_by, job.locked_at) == (STATUS_QUEUED, None, None)
        assert job.attempts == attempts  # the failed attempt stays counted
        assert job.last_error == "ThrottlingException: slow down"
        assert job.finished_at is None
    assert hooks.calls == []


async def test_retry_with_the_database_clock(sessions: Sessions, hooks: Hooks) -> None:
    job_id = await _running(sessions)
    async with sessions() as db:
        before = _utc((await db.execute(select(func.now()))).scalar_one())

    await outcomes.retry(job_id, WORKER, "timeout", session_factory=sessions)

    job = await _get(sessions, job_id)
    assert job.status == STATUS_QUEUED
    # First failure: 30 s with at most 20% jitter, from the database's clock.
    assert _utc(job.run_after) >= before + timedelta(seconds=23)


async def test_retry_after_the_last_attempt_fails(
    sessions: Sessions, hooks: Hooks
) -> None:
    job_id = await _running(sessions, attempts=3)

    outcome = await outcomes.retry(
        job_id, WORKER, "ThrottlingException", session_factory=sessions
    )

    assert outcome is Outcome.FAILED
    job = await _get(sessions, job_id)
    assert (job.status, job.last_error) == (STATUS_FAILED, "ThrottlingException")
    assert job.finished_at is not None
    assert hooks.calls == [("on_failed", STATUS_FAILED, 3)]


async def test_wait_returns_the_attempt_and_runs_on_waiting(
    sessions: Sessions, hooks: Hooks
) -> None:
    job_id = await _running(sessions, attempts=2)

    outcome = await outcomes.wait(
        job_id, WORKER, WAIT_NO_PROVIDER, session_factory=sessions
    )

    assert outcome is Outcome.WAITING
    job = await _get(sessions, job_id)
    assert (job.status, job.wait_reason) == (STATUS_WAITING, WAIT_NO_PROVIDER)
    assert (job.attempts, job.locked_by, job.locked_at) == (1, None, None)
    assert hooks.calls == [("on_waiting", STATUS_WAITING, 1)]


async def test_wait_is_refused_for_a_kind_without_a_provider(
    sessions: Sessions, hooks: Hooks
) -> None:
    job_id = await _running(sessions, "test.plain")

    with pytest.raises(OutcomeRefusedError):
        await outcomes.wait(job_id, WORKER, WAIT_NO_PROVIDER, session_factory=sessions)
    with pytest.raises(OutcomeRefusedError):
        await outcomes.wait(job_id, WORKER, "bored", session_factory=sessions)

    job = await _get(sessions, job_id)
    assert (job.status, job.attempts, job.locked_by) == (STATUS_RUNNING, 1, WORKER)


async def test_reschedule_returns_the_attempt(sessions: Sessions, hooks: Hooks) -> None:
    job_id = await _running(sessions, attempts=1)

    outcome = await outcomes.reschedule(
        job_id, WORKER, 30, session_factory=sessions, clock=lambda: FIXED
    )

    assert outcome is Outcome.RESCHEDULED
    job = await _get(sessions, job_id)
    assert (job.status, job.locked_by, job.locked_at) == (STATUS_QUEUED, None, None)
    assert (job.attempts, job.reschedules) == (0, 1)
    assert _utc(job.run_after) == FIXED + timedelta(seconds=30)
    assert hooks.calls == []


async def test_repeated_reschedules_leave_attempts_unchanged(
    sessions: Sessions, hooks: Hooks
) -> None:
    """Claim (+1) then reschedule (−1), twice: attempts end where they began."""
    job_id = await _running(sessions, attempts=1)
    for expected in (1, 2):
        await outcomes.reschedule(job_id, WORKER, 0, session_factory=sessions)
        async with sessions() as db:  # the next claim
            await db.execute(
                update(Job)
                .where(Job.id == job_id)
                .values(
                    status=STATUS_RUNNING, locked_by=WORKER, attempts=Job.attempts + 1
                )
            )
            await db.commit()
        job = await _get(sessions, job_id)
        assert (job.attempts, job.reschedules) == (1, expected)


async def test_reschedule_past_the_limit_fails(
    sessions: Sessions, hooks: Hooks
) -> None:
    job_id = await _running(sessions, reschedules=2)  # the kind allows 2

    outcome = await outcomes.reschedule(job_id, WORKER, 30, session_factory=sessions)

    assert outcome is Outcome.FAILED
    job = await _get(sessions, job_id)
    assert job.status == STATUS_FAILED
    assert job.reschedules == 2
    assert job.last_error is not None
    assert job.last_error.startswith(outcomes.ERROR_KIND_RESCHEDULE_LIMIT)
    assert hooks.calls == [("on_failed", STATUS_FAILED, 1)]


async def test_release_returns_the_attempt_and_queues_now(
    sessions: Sessions, hooks: Hooks
) -> None:
    job_id = await _running(sessions, attempts=2)

    assert await outcomes.release(job_id, WORKER, session_factory=sessions) == (
        Outcome.RELEASED
    )

    job = await _get(sessions, job_id)
    assert (job.status, job.attempts, job.locked_by) == (STATUS_QUEUED, 1, None)
    assert _utc(job.run_after) != T0


# --- hooks share the status change's transaction ------------------------------


async def test_hook_writes_commit_with_the_status_change(
    sessions: Sessions, hooks: Hooks
) -> None:
    hooks.marker = await _running(sessions, "test.plain", locked_by=None)
    job_id = await _running(sessions)

    await outcomes.fail(job_id, WORKER, "boom", session_factory=sessions)

    assert (await _get(sessions, hooks.marker)).last_error == "on_failed saw failed"


@pytest.mark.parametrize("which", ["fail", "retry", "wait", "reschedule"])
async def test_a_hook_error_rolls_the_status_change_back(
    sessions: Sessions, hooks: Hooks, which: str
) -> None:
    hooks.marker = await _running(sessions, "test.plain", locked_by=None)
    hooks.raise_after_write = True
    exhausted = 3 if which == "retry" else 1
    job_id = await _running(
        sessions, attempts=exhausted, reschedules=2 if which == "reschedule" else 0
    )

    with pytest.raises(RuntimeError, match="hook broke"):
        if which == "fail":
            await outcomes.fail(job_id, WORKER, "boom", session_factory=sessions)
        elif which == "retry":
            await outcomes.retry(job_id, WORKER, "boom", session_factory=sessions)
        elif which == "wait":
            await outcomes.wait(
                job_id, WORKER, WAIT_NO_PROVIDER, session_factory=sessions
            )
        else:
            await outcomes.reschedule(job_id, WORKER, 30, session_factory=sessions)

    job = await _get(sessions, job_id)
    assert (job.status, job.locked_by, job.attempts) == (
        STATUS_RUNNING,
        WORKER,
        exhausted,
    )
    assert job.last_error is None
    assert (await _get(sessions, hooks.marker)).last_error is None
    assert len(hooks.calls) == 1


# --- the lease ------------------------------------------------------------------


async def test_heartbeat_renews_the_lease(sessions: Sessions, hooks: Hooks) -> None:
    job_id = await _running(sessions)

    await outcomes.heartbeat(job_id, WORKER, session_factory=sessions)

    job = await _get(sessions, job_id)
    assert _utc(job.locked_at) > T0


async def test_heartbeat_fails_once_the_lease_is_taken(
    sessions: Sessions, hooks: Hooks
) -> None:
    job_id = await _running(sessions, locked_by=OTHER)

    with pytest.raises(LeaseLostError):
        await outcomes.heartbeat(job_id, WORKER, session_factory=sessions)

    assert _utc((await _get(sessions, job_id)).locked_at) == T0


@pytest.mark.parametrize(
    ("status", "locked_by"),
    [(STATUS_RUNNING, OTHER), (STATUS_QUEUED, None), (STATUS_QUEUED, WORKER)],
)
async def test_a_stale_worker_cannot_write_an_outcome(
    sessions: Sessions, hooks: Hooks, status: str, locked_by: str | None
) -> None:
    job_id = await _running(sessions, status=status, locked_by=locked_by)
    calls: list[Any] = [
        outcomes.succeed(job_id, WORKER, session_factory=sessions),
        outcomes.fail(job_id, WORKER, "boom", session_factory=sessions),
        outcomes.retry(job_id, WORKER, "boom", session_factory=sessions),
        outcomes.wait(job_id, WORKER, WAIT_NO_PROVIDER, session_factory=sessions),
        outcomes.reschedule(job_id, WORKER, 30, session_factory=sessions),
        outcomes.release(job_id, WORKER, session_factory=sessions),
    ]

    for call in calls:
        with pytest.raises(LeaseLostError):
            await call

    job = await _get(sessions, job_id)
    assert (job.status, job.locked_by, job.attempts, job.last_error) == (
        status,
        locked_by,
        1,
        None,
    )
    assert hooks.calls == []


# --- the handler's context ----------------------------------------------------


async def test_context_heartbeat_and_reschedule(
    sessions: Sessions, hooks: Hooks
) -> None:
    job_id = await _running(sessions, attempts=2)
    ctx = JobContext(
        job=await _get(sessions, job_id),
        kind=get_kind("test.read"),
        worker_id=WORKER,
        session_factory=sessions,
    )

    assert (ctx.job_id, ctx.attempt) == (job_id, 2)
    await ctx.heartbeat()
    with pytest.raises(RescheduleJob) as raised:
        ctx.reschedule(45)
    assert raised.value.after_seconds == 45

    other = JobContext(
        job=ctx.job, kind=ctx.kind, worker_id=OTHER, session_factory=sessions
    )
    with pytest.raises(LeaseLostError):
        await other.heartbeat()
