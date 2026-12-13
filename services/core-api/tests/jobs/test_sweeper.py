"""The sweeper: expired leases, provider waits, periodic runs, retention, gauge.

Runs on SQLite, and on PostgreSQL when ``TEST_DATABASE_URL`` is set; the
concurrent-sweeper case needs PostgreSQL and skips without it. Ages are judged
against an injected ``now`` except where the database clock is the point.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

import pytest
from prometheus_client import REGISTRY
from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.jobs import (
    JobContext,
    LeaseLostError,
    claim_next,
    job_kind,
    periodic_job,
    register_provider_check,
)
from app.jobs import outcomes
from app.jobs.sweeper import (
    periodic_dedupe_key,
    periodic_window_start,
    sweep_once,
)
from app.jobs.worker import JobWorker
from app.models.job import (
    STATUS_CANCELLED,
    STATUS_FAILED,
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_SUCCEEDED,
    STATUS_WAITING,
    WAIT_ALLOWANCE,
    WAIT_NO_PROVIDER,
    Job,
)

pytestmark = pytest.mark.asyncio

Sessions = async_sessionmaker[AsyncSession]

# In the past, so jobs due at T0 are due by the database clock too.
T0 = datetime(2026, 6, 1, 10, 30, tzinfo=timezone.utc)
LEASE = 90
DEAD = "host:1:deadbeef"


class Payload(BaseModel):
    n: int = 0


class State:
    """What the registered handlers, hooks and checks saw."""

    def __init__(self) -> None:
        self.handled: list[UUID] = []
        self.failed_hook: list[tuple[UUID, str]] = []
        self.hook_raises = False
        self.provider = False
        self.provider_calls = 0
        self.broken_calls = 0
        self.daily_started = asyncio.Event()
        self.daily_release = asyncio.Event()


@pytest.fixture
def state() -> State:
    return State()


@pytest.fixture(autouse=True)
def kinds(state: State) -> None:
    async def handler(ctx: JobContext, payload: Payload) -> None:
        state.handled.append(ctx.job_id)

    async def on_failed(db: AsyncSession, job: Job) -> None:
        state.failed_hook.append((job.id, job.status))
        if state.hook_raises:
            raise RuntimeError("hook failed")

    async def provider() -> bool:
        state.provider_calls += 1
        return state.provider

    async def broken() -> bool:
        state.broken_calls += 1
        raise RuntimeError("probe exploded")

    async def daily(ctx: JobContext, payload: Any) -> None:
        state.daily_started.set()
        await state.daily_release.wait()

    register_provider_check("test.sweep.provider", provider)
    register_provider_check("test.sweep.broken", broken)
    job_kind(
        "test.sweep.plain",
        payload_model=Payload,
        max_attempts=3,
        lease_seconds=LEASE,
        on_failed=on_failed,
    )(handler)
    job_kind("test.sweep.long", payload_model=Payload, lease_seconds=600)(handler)
    job_kind(
        "test.sweep.read",
        payload_model=Payload,
        needs_provider="test.sweep.provider",
    )(handler)
    job_kind(
        "test.sweep.read2",
        payload_model=Payload,
        needs_provider="test.sweep.provider",
    )(handler)
    job_kind(
        "test.sweep.probe",
        payload_model=Payload,
        needs_provider="test.sweep.broken",
    )(handler)
    periodic_job("test.sweep.daily", every=timedelta(days=1))(daily)


async def _add(sessions: Sessions, kind: str, **fields: Any) -> UUID:
    values: dict[str, Any] = {
        "kind": kind,
        "status": STATUS_QUEUED,
        "priority": 10,
        "payload": {"n": 1},
        "max_attempts": 3,
        "run_after": T0 - timedelta(hours=1),
    }
    values.update(fields)
    async with sessions() as db:
        job = Job(**values)
        db.add(job)
        await db.commit()
        return job.id


async def _running(sessions: Sessions, kind: str, **fields: Any) -> UUID:
    values: dict[str, Any] = {
        "status": STATUS_RUNNING,
        "locked_by": DEAD,
        "locked_at": T0 - timedelta(seconds=LEASE + 1),
        "attempts": 1,
    }
    values.update(fields)
    return await _add(sessions, kind, **values)


async def _get(sessions: Sessions, job_id: UUID) -> Job | None:
    async with sessions() as db:
        return await db.get(Job, job_id)


async def _jobs(sessions: Sessions, kind: str) -> list[Job]:
    async with sessions() as db:
        rows = await db.execute(
            select(Job).where(Job.kind == kind).order_by(Job.created_at)
        )
        return list(rows.scalars().all())


def _sample(name: str, **labels: str) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


# -- expired leases ----------------------------------------------------------


async def test_expired_lease_is_requeued_with_its_attempt_counted(
    sessions: Sessions, caplog: pytest.LogCaptureFixture
) -> None:
    expired = await _running(sessions, "test.sweep.plain", attempts=2)
    fresh = await _running(
        sessions, "test.sweep.plain", locked_at=T0 - timedelta(seconds=LEASE - 5)
    )
    # A longer lease is judged by its own kind's lease_seconds.
    long_lease = await _running(sessions, "test.sweep.long")
    before = _sample(
        "core_api_jobs_total", kind="test.sweep.plain", outcome="lease_expired"
    )

    with caplog.at_level(logging.INFO, logger="app.jobs.sweeper"):
        result = await sweep_once(sessions, now=T0)

    assert (result.lease_requeued, result.lease_failed) == (1, 0)
    job = await _get(sessions, expired)
    assert job is not None
    assert (job.status, job.locked_by, job.locked_at, job.attempts) == (
        STATUS_QUEUED,
        None,
        None,
        2,
    )
    for still in (fresh, long_lease):
        row = await _get(sessions, still)
        assert row is not None and row.status == STATUS_RUNNING
    assert (
        _sample("core_api_jobs_total", kind="test.sweep.plain", outcome="lease_expired")
        == before + 1
    )
    [record] = [r for r in caplog.records if r.message == "jobs.lease_expired"]
    assert record.__dict__["job_id"] == str(expired)
    assert record.__dict__["locked_by"] == DEAD
    assert "payload" not in record.__dict__


async def test_killed_worker_job_is_reclaimed_by_another_worker_and_finishes(
    sessions: Sessions, state: State
) -> None:
    job_id = await _add(sessions, "test.sweep.plain", run_after=T0)
    dead = await claim_next(DEAD, session_factory=sessions)
    assert dead is not None and dead.id == job_id

    # The worker is killed: no heartbeat, no outcome. Within the lease
    # (database clock) nothing changes.
    assert (await sweep_once(sessions)).lease_requeued == 0
    still = await _get(sessions, job_id)
    assert still is not None
    assert (still.status, still.locked_by) == (STATUS_RUNNING, DEAD)

    # Once locked_at is older than the lease, the sweeper re-queues it.
    async with sessions() as db:
        await db.execute(
            update(Job)
            .where(Job.id == job_id)
            .values(locked_at=datetime.now(timezone.utc) - timedelta(minutes=5))
        )
        await db.commit()
    assert (await sweep_once(sessions)).lease_requeued == 1

    second = JobWorker(worker_id="host:2:cafef00d", session_factory=sessions)
    claimed = await claim_next(second.worker_id, session_factory=sessions)
    assert claimed is not None and claimed.id == job_id and claimed.attempts == 2
    await second.run_job(claimed)

    assert state.handled == [job_id]
    job = await _get(sessions, job_id)
    assert job is not None and job.status == STATUS_SUCCEEDED
    # The killed worker, were it to come back, can write nothing.
    with pytest.raises(LeaseLostError):
        await outcomes.succeed(job_id, DEAD, session_factory=sessions)


async def test_lease_expiry_on_the_last_attempt_fails_and_runs_on_failed(
    sessions: Sessions, state: State
) -> None:
    job_id = await _running(sessions, "test.sweep.plain", attempts=3)

    result = await sweep_once(sessions, now=T0)

    assert (result.lease_requeued, result.lease_failed) == (0, 1)
    job = await _get(sessions, job_id)
    assert job is not None
    assert (job.status, job.locked_by, job.attempts) == (STATUS_FAILED, None, 3)
    assert job.last_error is not None and job.last_error.startswith("lease_expired")
    assert job.finished_at is not None
    # The hook saw the failed job, inside the status change's transaction.
    assert state.failed_hook == [(job_id, STATUS_FAILED)]


async def test_a_failing_on_failed_hook_leaves_the_job_for_the_next_cycle(
    sessions: Sessions, state: State
) -> None:
    job_id = await _running(sessions, "test.sweep.plain", attempts=3)
    state.hook_raises = True

    result = await sweep_once(sessions, now=T0)

    assert (result.lease_failed, result.errors) == (0, [])
    job = await _get(sessions, job_id)
    assert job is not None and job.status == STATUS_RUNNING

    state.hook_raises = False
    assert (await sweep_once(sessions, now=T0)).lease_failed == 1


async def test_running_jobs_of_unknown_kinds_are_left_alone(
    sessions: Sessions,
) -> None:
    job_id = await _running(
        sessions, "test.sweep.elsewhere", locked_at=T0 - timedelta(days=1)
    )

    await sweep_once(sessions, now=T0)

    job = await _get(sessions, job_id)
    assert job is not None and job.status == STATUS_RUNNING


# -- provider waits ----------------------------------------------------------


async def test_waiting_job_resumes_when_its_check_flips(
    sessions: Sessions, state: State
) -> None:
    waiting = {
        "status": STATUS_WAITING,
        "wait_reason": WAIT_NO_PROVIDER,
        "run_after": T0,
    }
    first = await _add(sessions, "test.sweep.read", **waiting)
    second = await _add(sessions, "test.sweep.read2", **waiting)
    allowance = await _add(
        sessions, "test.sweep.read", **{**waiting, "wait_reason": WAIT_ALLOWANCE}
    )

    result = await sweep_once(sessions, now=T0)
    assert result.waiting_requeued == 0
    # Two kinds share the provider: its check ran once.
    assert state.provider_calls == 1
    for job_id in (first, second):
        job = await _get(sessions, job_id)
        assert job is not None and job.status == STATUS_WAITING

    state.provider = True
    result = await sweep_once(sessions, now=T0)

    assert result.waiting_requeued == 2
    assert state.provider_calls == 2
    for job_id in (first, second):
        job = await _get(sessions, job_id)
        assert job is not None
        assert (job.status, job.wait_reason, job.attempts) == (STATUS_QUEUED, None, 0)
    held = await _get(sessions, allowance)
    assert held is not None and held.status == STATUS_WAITING

    # Queued again, the job is claimed and run by a worker.
    worker = JobWorker(worker_id="host:3:abcdef01", session_factory=sessions)
    claimed = await claim_next(worker.worker_id, session_factory=sessions)
    assert claimed is not None and claimed.id in (first, second)
    await worker.run_job(claimed)
    assert state.handled == [claimed.id]


async def test_a_check_that_raises_keeps_jobs_waiting(
    sessions: Sessions, state: State
) -> None:
    job_id = await _add(
        sessions,
        "test.sweep.probe",
        status=STATUS_WAITING,
        wait_reason=WAIT_NO_PROVIDER,
    )

    result = await sweep_once(sessions, now=T0)

    assert (result.waiting_requeued, result.errors) == (0, [])
    assert state.broken_calls == 1
    job = await _get(sessions, job_id)
    assert job is not None and job.status == STATUS_WAITING


# -- periodic jobs -----------------------------------------------------------


async def test_window_start_floors_to_the_period_since_the_epoch() -> None:
    day = timedelta(days=1)
    start = datetime(2026, 6, 1, tzinfo=timezone.utc)
    assert periodic_window_start(T0, day) == start
    assert periodic_window_start(start, day) == start
    assert periodic_window_start(T0, timedelta(hours=1)) == datetime(
        2026, 6, 1, 10, tzinfo=timezone.utc
    )
    assert periodic_dedupe_key("x", start) == "periodic:x:2026-06-01T00:00:00+00:00"


async def test_periodic_job_is_enqueued_once_per_window(
    sessions: Sessions, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="app.jobs.sweeper"):
        first = await sweep_once(sessions, now=T0)
        again = await sweep_once(sessions, now=T0 + timedelta(hours=5))

    assert first.periodic_enqueued == ["test.sweep.daily"]
    assert again.periodic_enqueued == []
    [job] = await _jobs(sessions, "test.sweep.daily")
    assert job.dedupe_key == "periodic:test.sweep.daily:2026-06-01T00:00:00+00:00"
    assert (job.user_id, job.payload, job.status) == (None, {}, STATUS_QUEUED)
    assert [r.message for r in caplog.records].count("jobs.periodic_enqueued") == 1

    next_day = await sweep_once(sessions, now=T0 + timedelta(days=1))

    assert next_day.periodic_enqueued == ["test.sweep.daily"]
    keys = [j.dedupe_key for j in await _jobs(sessions, "test.sweep.daily")]
    assert sorted(keys) == [
        "periodic:test.sweep.daily:2026-06-01T00:00:00+00:00",
        "periodic:test.sweep.daily:2026-06-02T00:00:00+00:00",
    ]


async def test_two_sweepers_in_one_window_enqueue_once(
    db_engine: AsyncEngine, sessions: Sessions
) -> None:
    if db_engine.dialect.name != "postgresql":
        pytest.skip("needs PostgreSQL (TEST_DATABASE_URL) for concurrent sweeps")

    await asyncio.gather(*(sweep_once(sessions, now=T0) for _ in range(4)))

    assert len(await _jobs(sessions, "test.sweep.daily")) == 1


async def test_periodic_run_still_going_does_not_start_a_second(
    sessions: Sessions, state: State
) -> None:
    await sweep_once(sessions, now=T0)
    worker = JobWorker(worker_id="host:4:00000001", session_factory=sessions)
    first = await claim_next(worker.worker_id, session_factory=sessions)
    assert first is not None and first.kind == "test.sweep.daily"
    running = asyncio.create_task(worker.run_job(first))
    await asyncio.wait_for(state.daily_started.wait(), timeout=5)

    # The next window's run is queued but not claimed while the first runs.
    assert (await sweep_once(sessions, now=T0 + timedelta(days=1))).periodic_enqueued
    assert await claim_next("host:5:00000002", session_factory=sessions) is None

    state.daily_release.set()
    await asyncio.wait_for(running, timeout=5)
    second = await claim_next("host:5:00000002", session_factory=sessions)
    assert second is not None and second.kind == "test.sweep.daily"
    assert second.id != first.id


# -- retention ---------------------------------------------------------------


async def test_retention_by_age_and_status(sessions: Sessions) -> None:
    def ago(days: float) -> dict[str, Any]:
        return {"finished_at": T0 - timedelta(days=days)}

    kind = "test.sweep.plain"
    removed = [
        await _add(sessions, kind, status=STATUS_SUCCEEDED, **ago(31)),
        await _add(sessions, kind, status=STATUS_FAILED, **ago(91)),
        await _add(sessions, kind, status=STATUS_CANCELLED, **ago(91)),
        # Cancelled without finished_at: aged by its last change.
        await _add(
            sessions,
            kind,
            status=STATUS_CANCELLED,
            updated_at=T0 - timedelta(days=100),
        ),
    ]
    kept = [
        await _add(sessions, kind, status=STATUS_SUCCEEDED, **ago(29)),
        await _add(sessions, kind, status=STATUS_FAILED, **ago(60)),
        await _add(sessions, kind, status=STATUS_CANCELLED, **ago(89)),
        await _add(
            sessions, kind, status=STATUS_QUEUED, created_at=T0 - timedelta(days=400)
        ),
        await _add(
            sessions,
            kind,
            status=STATUS_WAITING,
            wait_reason=WAIT_NO_PROVIDER,
            updated_at=T0 - timedelta(days=400),
        ),
    ]

    result = await sweep_once(sessions, now=T0)

    assert result.deleted == len(removed)
    for job_id in removed:
        assert await _get(sessions, job_id) is None
    for job_id in kept:
        assert await _get(sessions, job_id) is not None


# -- gauge and unknown kinds -------------------------------------------------


async def test_gauge_counts_jobs_by_kind_and_status(sessions: Sessions) -> None:
    kind = "test.sweep.long"
    await _add(sessions, kind)
    await _add(sessions, kind)
    done = await _add(sessions, kind, status=STATUS_SUCCEEDED, finished_at=T0)

    result = await sweep_once(sessions, now=T0)

    assert result.counts[(kind, STATUS_QUEUED)] == 2
    assert _sample("core_api_jobs_queued", kind=kind, status=STATUS_QUEUED) == 2
    assert _sample("core_api_jobs_queued", kind=kind, status=STATUS_SUCCEEDED) == 1

    # Thirty-one days later the succeeded job is gone: its pair drops to 0.
    await sweep_once(sessions, now=T0 + timedelta(days=31))

    assert await _get(sessions, done) is None
    assert _sample("core_api_jobs_queued", kind=kind, status=STATUS_SUCCEEDED) == 0
    assert _sample("core_api_jobs_queued", kind=kind, status=STATUS_QUEUED) == 2


async def test_queued_jobs_of_unknown_kinds_are_logged_and_left(
    sessions: Sessions, caplog: pytest.LogCaptureFixture
) -> None:
    job_id = await _add(
        sessions, "test.sweep.newer", payload={"letter": "Dearest Margaret"}
    )

    with caplog.at_level(logging.WARNING, logger="app.jobs.sweeper"):
        result = await sweep_once(sessions, now=T0)

    assert result.unknown_kinds == {"test.sweep.newer": 1}
    job = await _get(sessions, job_id)
    assert job is not None and job.status == STATUS_QUEUED
    [record] = [r for r in caplog.records if r.message == "jobs.unknown_kind_queued"]
    assert record.__dict__["counts"] == {"test.sweep.newer": 1}
    assert "Dearest Margaret" not in repr(record.__dict__)
