"""The worker: outcome mapping, provider waits, timeouts, lease loss and stop().

Runs on SQLite, and on PostgreSQL when ``TEST_DATABASE_URL`` is set. Most cases
claim a job and call ``run_job`` directly; the loop cases start the worker with
one loop and tiny intervals.
"""

import asyncio
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

import pytest
from pydantic import BaseModel
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.ai import AIProviderError
from app.jobs import (
    JobContext,
    PermanentJobError,
    RetryableJobError,
    claim_next,
    job_kind,
    register_provider_check,
)
from app.jobs.worker import JobWorker
from app.models.job import (
    STATUS_FAILED,
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_SUCCEEDED,
    STATUS_WAITING,
    WAIT_NO_PROVIDER,
    Job,
)

pytestmark = pytest.mark.asyncio

T0 = datetime(2020, 1, 1, tzinfo=timezone.utc)
OTHER = "host:2:bbbbbbbb"
SECRET = "Dearest Margaret, the letter text"

Sessions = async_sessionmaker[AsyncSession]


class Payload(BaseModel):
    n: int = 0


class Recorder:
    """A handler whose behaviour each test sets, recording what it saw."""

    def __init__(self) -> None:
        self.calls: list[tuple[int, int]] = []  # (attempt, payload.n)
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.cancelled = False
        self.raises: list[BaseException | None] = []
        self.block = False
        self.sleep = 0.0
        self.reschedule_after: float | None = None

    async def __call__(self, ctx: JobContext, payload: Payload) -> None:
        assert isinstance(payload, Payload)
        self.calls.append((ctx.attempt, payload.n))
        self.started.set()
        try:
            if self.block:
                await self.release.wait()
            if self.sleep:
                await asyncio.sleep(self.sleep)
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        if self.reschedule_after is not None:
            ctx.reschedule(self.reschedule_after)
        if self.raises:
            exc = self.raises.pop(0)
            if exc is not None:
                raise exc


@pytest.fixture
def handler() -> Recorder:
    return Recorder()


@pytest.fixture
def checks() -> dict[str, bool]:
    """Provider availability by name; flip a value to change a check."""
    state = {"test.provider": True}

    async def provider() -> bool:
        return state["test.provider"]

    async def broken() -> bool:
        raise RuntimeError("provider probe exploded")

    register_provider_check("test.provider", provider)
    register_provider_check("test.broken", broken)
    return state


@pytest.fixture(autouse=True)
def kinds(handler: Recorder, checks: dict[str, bool]) -> None:
    job_kind("test.plain", payload_model=Payload, max_attempts=3)(handler)
    job_kind(
        "test.read",
        payload_model=Payload,
        max_attempts=3,
        needs_provider="test.provider",
    )(handler)
    job_kind(
        "test.probe",
        payload_model=Payload,
        max_attempts=3,
        needs_provider="test.broken",
    )(handler)
    job_kind("test.slow", payload_model=Payload, timeout_seconds=1)(handler)


def _worker(sessions: Sessions, **kwargs: Any) -> JobWorker:
    options: dict[str, Any] = {
        "session_factory": sessions,
        "idle_sleep_seconds": 0.01,
        # Slow by default: cancelling a heartbeat that is mid-query would
        # invalidate the connection, and a fresh in-memory SQLite connection is
        # an empty database. Tests that need heartbeats ask for them.
        "heartbeat_seconds": 60,
        "grace_seconds": 0.05,
        "concurrency": 1,
        "worker_id": "host:1:aaaaaaaa",
    }
    options.update(kwargs)
    return JobWorker(**options)


async def _add(sessions: Sessions, kind: str = "test.plain", **payload: Any) -> UUID:
    async with sessions() as db:
        job = Job(
            kind=kind,
            status=STATUS_QUEUED,
            priority=10,
            payload={"n": 1, **payload},
            attempts=0,
            max_attempts=3,
            reschedules=0,
            run_after=T0,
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


async def _claim_and_run(worker: JobWorker, sessions: Sessions, job_id: UUID) -> None:
    job = await claim_next(worker.worker_id, session_factory=sessions)
    assert job is not None and job.id == job_id
    await worker.run_job(job)


async def _due_now(sessions: Sessions, job_id: UUID) -> None:
    async with sessions() as db:
        await db.execute(update(Job).where(Job.id == job_id).values(run_after=T0))
        await db.commit()


class TestOutcomes:
    async def test_success(self, sessions: Sessions, handler: Recorder) -> None:
        job_id = await _add(sessions)
        await _claim_and_run(_worker(sessions), sessions, job_id)

        job = await _get(sessions, job_id)
        assert job.status == STATUS_SUCCEEDED
        assert job.attempts == 1
        assert job.locked_by is None
        assert job.finished_at is not None
        assert handler.calls == [(1, 1)]

    @pytest.mark.parametrize(
        ("error", "error_kind"),
        [
            (RetryableJobError("throttled upstream"), "retryable"),
            (
                AIProviderError(SECRET, retryable=True, code="rate_limit"),
                "ai_provider.rate_limit",
            ),
        ],
    )
    async def test_retryable_failure_then_success(
        self,
        sessions: Sessions,
        handler: Recorder,
        error: Exception,
        error_kind: str,
    ) -> None:
        worker = _worker(sessions)
        handler.raises = [error, None]
        job_id = await _add(sessions)

        await _claim_and_run(worker, sessions, job_id)
        job = await _get(sessions, job_id)
        assert job.status == STATUS_QUEUED
        assert job.attempts == 1
        assert job.locked_by is None
        assert job.last_error is not None
        assert job.last_error.startswith(error_kind)
        assert SECRET not in job.last_error

        await _due_now(sessions, job_id)
        await _claim_and_run(worker, sessions, job_id)
        job = await _get(sessions, job_id)
        assert job.status == STATUS_SUCCEEDED
        assert job.attempts == 2
        assert handler.calls == [(1, 1), (2, 1)]

    @pytest.mark.parametrize(
        ("error", "error_kind"),
        [
            (PermanentJobError("image unreadable"), "permanent"),
            (
                AIProviderError(SECRET, retryable=False, code="invalid_request"),
                "ai_provider.invalid_request",
            ),
            (ValueError(SECRET), "unexpected: ValueError"),
        ],
    )
    async def test_permanent_failure(
        self,
        sessions: Sessions,
        handler: Recorder,
        error: Exception,
        error_kind: str,
    ) -> None:
        handler.raises = [error]
        job_id = await _add(sessions)
        await _claim_and_run(_worker(sessions), sessions, job_id)

        job = await _get(sessions, job_id)
        assert job.status == STATUS_FAILED
        assert job.attempts == 1
        assert job.finished_at is not None
        assert job.last_error is not None
        assert job.last_error.startswith(error_kind)
        assert SECRET not in job.last_error

    async def test_invalid_payload_fails_without_running(
        self, sessions: Sessions, handler: Recorder
    ) -> None:
        job_id = await _add(sessions, n=SECRET)
        await _claim_and_run(_worker(sessions), sessions, job_id)

        job = await _get(sessions, job_id)
        assert job.status == STATUS_FAILED
        assert job.last_error == "invalid_payload"
        assert handler.calls == []

    async def test_timeout_retries(self, sessions: Sessions, handler: Recorder) -> None:
        handler.sleep = 5.0
        job_id = await _add(sessions, "test.slow")
        await _claim_and_run(_worker(sessions), sessions, job_id)

        job = await _get(sessions, job_id)
        assert job.status == STATUS_QUEUED
        assert job.attempts == 1
        assert job.last_error == "timeout"
        assert handler.cancelled

    async def test_reschedule_returns_the_attempt(
        self, sessions: Sessions, handler: Recorder
    ) -> None:
        handler.reschedule_after = 30.0
        job_id = await _add(sessions)
        await _claim_and_run(_worker(sessions), sessions, job_id)

        job = await _get(sessions, job_id)
        assert job.status == STATUS_QUEUED
        assert job.attempts == 0
        assert job.reschedules == 1


class TestProviders:
    async def test_failing_check_waits_without_calling_handler(
        self, sessions: Sessions, handler: Recorder, checks: dict[str, bool]
    ) -> None:
        checks["test.provider"] = False
        job_id = await _add(sessions, "test.read")
        await _claim_and_run(_worker(sessions), sessions, job_id)

        job = await _get(sessions, job_id)
        assert job.status == STATUS_WAITING
        assert job.wait_reason == WAIT_NO_PROVIDER
        assert job.attempts == 0
        assert job.locked_by is None
        assert handler.calls == []

    async def test_check_that_raises_counts_as_unavailable(
        self, sessions: Sessions, handler: Recorder
    ) -> None:
        job_id = await _add(sessions, "test.probe")
        await _claim_and_run(_worker(sessions), sessions, job_id)

        job = await _get(sessions, job_id)
        assert job.status == STATUS_WAITING
        assert handler.calls == []

    async def test_passing_check_runs_the_handler(
        self, sessions: Sessions, handler: Recorder
    ) -> None:
        job_id = await _add(sessions, "test.read")
        await _claim_and_run(_worker(sessions), sessions, job_id)

        assert (await _get(sessions, job_id)).status == STATUS_SUCCEEDED
        assert handler.calls == [(1, 1)]

    async def test_kind_without_provider_runs_when_every_check_fails(
        self, sessions: Sessions, handler: Recorder, checks: dict[str, bool]
    ) -> None:
        checks["test.provider"] = False  # and test.broken always raises
        job_id = await _add(sessions, "test.plain")
        await _claim_and_run(_worker(sessions), sessions, job_id)

        job = await _get(sessions, job_id)
        assert job.status == STATUS_SUCCEEDED
        assert job.wait_reason is None
        assert handler.calls == [(1, 1)]


class TestLease:
    async def _take_lease(self, sessions: Sessions, job_id: UUID) -> None:
        async with sessions() as db:
            await db.execute(
                update(Job).where(Job.id == job_id).values(locked_by=OTHER, attempts=2)
            )
            await db.commit()

    async def test_heartbeat_finding_lease_taken_cancels_handler(
        self, sessions: Sessions, handler: Recorder
    ) -> None:
        handler.block = True
        worker = _worker(sessions, heartbeat_seconds=0.02)
        job_id = await _add(sessions)
        job = await claim_next(worker.worker_id, session_factory=sessions)
        assert job is not None

        run = asyncio.create_task(worker.run_job(job))
        await asyncio.wait_for(handler.started.wait(), 2)
        await self._take_lease(sessions, job_id)
        await asyncio.wait_for(run, 2)

        assert handler.cancelled
        job = await _get(sessions, job_id)
        # The new owner's lease is untouched.
        assert job.status == STATUS_RUNNING
        assert job.locked_by == OTHER
        assert job.attempts == 2

    async def test_outcome_after_lease_taken_is_ignored(
        self, sessions: Sessions, handler: Recorder
    ) -> None:
        handler.block = True
        worker = _worker(sessions, heartbeat_seconds=60)
        job_id = await _add(sessions)
        job = await claim_next(worker.worker_id, session_factory=sessions)
        assert job is not None

        run = asyncio.create_task(worker.run_job(job))
        await asyncio.wait_for(handler.started.wait(), 2)
        await self._take_lease(sessions, job_id)
        handler.release.set()
        await asyncio.wait_for(run, 2)

        job = await _get(sessions, job_id)
        assert job.status == STATUS_RUNNING
        assert job.locked_by == OTHER


class TestLoop:
    async def test_loop_claims_and_runs_jobs(
        self, sessions: Sessions, handler: Recorder
    ) -> None:
        first = await _add(sessions)
        second = await _add(sessions, n=2)
        worker = _worker(sessions)
        await worker.start()
        try:
            for _ in range(200):
                if len(handler.calls) == 2:
                    break
                await asyncio.sleep(0.01)
        finally:
            await worker.stop()

        assert sorted(n for _, n in handler.calls) == [1, 2]
        assert (await _get(sessions, first)).status == STATUS_SUCCEEDED
        assert (await _get(sessions, second)).status == STATUS_SUCCEEDED

    async def test_stop_waits_for_a_handler_within_grace(
        self, sessions: Sessions, handler: Recorder
    ) -> None:
        handler.sleep = 0.05
        job_id = await _add(sessions)
        worker = _worker(sessions, grace_seconds=2)
        await worker.start()
        await asyncio.wait_for(handler.started.wait(), 2)
        await worker.stop()

        assert not handler.cancelled
        assert (await _get(sessions, job_id)).status == STATUS_SUCCEEDED

    async def test_stop_releases_running_jobs(
        self, sessions: Sessions, handler: Recorder
    ) -> None:
        handler.block = True
        job_id = await _add(sessions)
        worker = _worker(sessions, grace_seconds=0.05)
        await worker.start()
        await asyncio.wait_for(handler.started.wait(), 2)
        assert (await _get(sessions, job_id)).attempts == 1

        await asyncio.wait_for(worker.stop(), 5)

        assert handler.cancelled
        job = await _get(sessions, job_id)
        assert job.status == STATUS_QUEUED
        assert job.attempts == 0
        assert job.locked_by is None
        assert job.locked_at is None
        assert not worker.running

    async def test_sweep_hook_runs_until_stop(self, sessions: Sessions) -> None:
        sweeps = 0

        async def sweep() -> None:
            nonlocal sweeps
            sweeps += 1

        worker = _worker(sessions, sweep=sweep, sweep_interval_seconds=0.01)
        await worker.start()
        await asyncio.sleep(0.05)
        await worker.stop()
        seen = sweeps
        await asyncio.sleep(0.03)

        assert seen >= 1
        assert sweeps == seen
