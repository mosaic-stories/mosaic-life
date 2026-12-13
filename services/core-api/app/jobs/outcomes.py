"""How a claimed job's run ends, and the exceptions handlers raise to say so.

Each outcome is one transaction of its own. It locks the job's row and
proceeds only while the job is still ``running`` under this worker's lease
(``locked_by``); otherwise it writes nothing and raises ``LeaseLostError``, so
a stale worker can never overwrite a job the sweeper re-queued or another
worker now runs. ``on_failed`` and ``on_waiting`` run inside that transaction:
if a hook raises, the status change rolls back with it.

Times come from the database clock (``now()``) unless a ``clock`` is passed,
which tests use to fix it. See the ``page-to-story`` OpenSpec change (D1).
Logs, spans and metrics are the worker's: these functions return the
``Outcome`` that happened.
"""

import random
from collections.abc import Callable
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..database import get_async_session_factory
from ..models.job import (
    LAST_ERROR_MAX_LENGTH,
    STATUS_FAILED,
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_SUCCEEDED,
    STATUS_WAITING,
    WAIT_REASONS,
    Job,
)
from .registry import JobHook, JobKind, UnknownJobKindError, get_kind

Clock = Callable[[], datetime]
SessionFactory = async_sessionmaker[AsyncSession]

BACKOFF_BASE_SECONDS = 30.0
BACKOFF_CAP_SECONDS = 30 * 60.0
BACKOFF_JITTER = 0.2

ERROR_KIND_RESCHEDULE_LIMIT = "reschedule_limit"


class Outcome(StrEnum):
    """What an outcome function did; also the ``outcome`` metric label."""

    SUCCEEDED = "succeeded"
    RETRIED = "retried"
    RESCHEDULED = "rescheduled"
    FAILED = "failed"
    WAITING = "waiting"
    RELEASED = "released"


class RetryableJobError(Exception):
    """A temporary failure: run the job again after a backoff."""

    error_kind = "retryable"


class PermanentJobError(Exception):
    """The job can never succeed; retrying will not help."""

    error_kind = "permanent"


class RescheduleJob(Exception):
    """Raised by ``JobContext.reschedule``: run again after ``after_seconds``.

    The run returns its attempt; it is not a failure.
    """

    def __init__(self, after_seconds: float) -> None:
        if after_seconds < 0:
            raise ValueError("after_seconds must not be negative")
        super().__init__(f"reschedule after {after_seconds:g}s")
        self.after_seconds = after_seconds


class LeaseLostError(Exception):
    """The job is no longer running under this worker's lease."""

    def __init__(self, job_id: UUID, worker_id: str) -> None:
        super().__init__(f"job {job_id} is no longer leased to {worker_id}")
        self.job_id = job_id
        self.worker_id = worker_id


class OutcomeRefusedError(ValueError):
    """The outcome does not apply to this job's kind."""


def format_error(error_kind: str, message: str | None = None) -> str:
    """``last_error``: the error kind and a short message, never content."""
    text = error_kind if not message else f"{error_kind}: {message}"
    if len(text) <= LAST_ERROR_MAX_LENGTH:
        return text
    return text[: LAST_ERROR_MAX_LENGTH - 1] + "…"


def backoff_delay(attempt: int, rng: random.Random | None = None) -> timedelta:
    """Delay before retrying after failed attempt ``attempt`` (1-based).

    30 s × 2^(attempt−1), capped at 30 min, then ±20% jitter (so jobs that
    reached the cap still spread out).
    """
    exponent = max(attempt, 1) - 1
    base = min(BACKOFF_BASE_SECONDS * 2.0 ** min(exponent, 32), BACKOFF_CAP_SECONDS)
    jitter = (rng or random).uniform(1 - BACKOFF_JITTER, 1 + BACKOFF_JITTER)
    return timedelta(seconds=base * jitter)


def _kind_or_none(name: str) -> JobKind | None:
    try:
        return get_kind(name)
    except UnknownJobKindError:
        return None


async def _now(db: AsyncSession, clock: Clock | None) -> datetime:
    if clock is not None:
        return clock()
    value = (await db.execute(select(func.now()))).scalar_one()
    if not isinstance(value, datetime):  # pragma: no cover - driver specific
        raise TypeError(f"database now() returned {type(value).__name__}")
    return value


async def _lock_leased(db: AsyncSession, job_id: UUID, worker_id: str) -> Job:
    """Lock the job's row if it is running under ``worker_id``'s lease."""
    job = (
        await db.execute(
            select(Job)
            .where(
                Job.id == job_id,
                Job.status == STATUS_RUNNING,
                Job.locked_by == worker_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if job is None:
        raise LeaseLostError(job_id, worker_id)
    return job


async def _write(
    db: AsyncSession, job_id: UUID, worker_id: str, values: dict[str, Any]
) -> Job:
    """Apply ``values`` to the leased job and return its new state."""
    stmt = (
        update(Job)
        .where(
            Job.id == job_id,
            Job.status == STATUS_RUNNING,
            Job.locked_by == worker_id,
        )
        .values(**values, updated_at=func.now())
        .returning(Job)
        .execution_options(synchronize_session=False, populate_existing=True)
    )
    job = (await db.execute(stmt)).scalar_one_or_none()
    if job is None:  # pragma: no cover - the row is locked by _lock_leased
        raise LeaseLostError(job_id, worker_id)
    return job


async def _finish(
    db: AsyncSession,
    job_id: UUID,
    worker_id: str,
    values: dict[str, Any],
    hook: JobHook | None,
) -> None:
    """Write ``values``, run ``hook`` in the same transaction, then commit.

    If the hook raises, the transaction rolls back and the error propagates.
    """
    try:
        job = await _write(db, job_id, worker_id, values)
        if hook is not None:
            await hook(db, job)
        await db.commit()
    except BaseException:
        await db.rollback()
        raise


def _released(**values: Any) -> dict[str, Any]:
    """Values that end the lease."""
    return {"locked_by": None, "locked_at": None, **values}


def _failed_values(error: str) -> dict[str, Any]:
    return _released(
        status=STATUS_FAILED,
        last_error=error,
        wait_reason=None,
        finished_at=func.now(),
    )


async def succeed(
    job_id: UUID,
    worker_id: str,
    *,
    session_factory: SessionFactory | None = None,
) -> Outcome:
    """Mark the job ``succeeded``."""
    async with (session_factory or get_async_session_factory())() as db:
        await _lock_leased(db, job_id, worker_id)
        values = _released(
            status=STATUS_SUCCEEDED, wait_reason=None, finished_at=func.now()
        )
        await _finish(db, job_id, worker_id, values, None)
    return Outcome.SUCCEEDED


async def fail(
    job_id: UUID,
    worker_id: str,
    error_kind: str,
    message: str | None = None,
    *,
    session_factory: SessionFactory | None = None,
) -> Outcome:
    """Mark the job ``failed`` and run the kind's ``on_failed`` hook."""
    async with (session_factory or get_async_session_factory())() as db:
        job = await _lock_leased(db, job_id, worker_id)
        kind = _kind_or_none(job.kind)
        await _finish(
            db,
            job_id,
            worker_id,
            _failed_values(format_error(error_kind, message)),
            kind.on_failed if kind else None,
        )
    return Outcome.FAILED


async def retry(
    job_id: UUID,
    worker_id: str,
    error_kind: str,
    message: str | None = None,
    *,
    session_factory: SessionFactory | None = None,
    clock: Clock | None = None,
    rng: random.Random | None = None,
) -> Outcome:
    """Queue the job again after a backoff, or fail it if attempts are used up.

    Returns ``Outcome.RETRIED`` or, once ``attempts`` has reached
    ``max_attempts``, ``Outcome.FAILED`` (``on_failed`` runs).
    """
    error = format_error(error_kind, message)
    async with (session_factory or get_async_session_factory())() as db:
        job = await _lock_leased(db, job_id, worker_id)
        if job.attempts >= job.max_attempts:
            kind = _kind_or_none(job.kind)
            await _finish(
                db,
                job_id,
                worker_id,
                _failed_values(error),
                kind.on_failed if kind else None,
            )
            return Outcome.FAILED
        run_after = await _now(db, clock) + backoff_delay(job.attempts, rng)
        values = _released(status=STATUS_QUEUED, run_after=run_after, last_error=error)
        await _finish(db, job_id, worker_id, values, None)
    return Outcome.RETRIED


async def wait(
    job_id: UUID,
    worker_id: str,
    reason: str,
    *,
    session_factory: SessionFactory | None = None,
) -> Outcome:
    """Park the job as ``waiting`` for ``reason``, returning its attempt.

    Runs the kind's ``on_waiting`` hook. Refused (``OutcomeRefusedError``) for
    a kind that declares no ``needs_provider``, or an unknown reason; the
    sweeper re-queues the job once its provider check passes.
    """
    if reason not in WAIT_REASONS:
        raise OutcomeRefusedError(f"unknown wait reason {reason!r}")
    async with (session_factory or get_async_session_factory())() as db:
        job = await _lock_leased(db, job_id, worker_id)
        kind = _kind_or_none(job.kind)
        if kind is None or kind.needs_provider is None:
            # Leaving the block rolls back and releases the row lock.
            raise OutcomeRefusedError(
                f"job kind {job.kind!r} declares no provider and never waits"
            )
        values = _released(
            status=STATUS_WAITING,
            wait_reason=reason,
            attempts=Job.attempts - 1,
        )
        await _finish(db, job_id, worker_id, values, kind.on_waiting)
    return Outcome.WAITING


async def reschedule(
    job_id: UUID,
    worker_id: str,
    after_seconds: float,
    *,
    session_factory: SessionFactory | None = None,
    clock: Clock | None = None,
) -> Outcome:
    """Queue the job to run again after ``after_seconds``, returning its attempt.

    Increments ``reschedules``. A job that has already used its kind's
    ``max_reschedules`` fails instead with ``reschedule_limit`` (``on_failed``
    runs) and ``Outcome.FAILED`` is returned.
    """
    if after_seconds < 0:
        raise ValueError("after_seconds must not be negative")
    async with (session_factory or get_async_session_factory())() as db:
        job = await _lock_leased(db, job_id, worker_id)
        kind = _kind_or_none(job.kind)
        limit = kind.max_reschedules if kind else 0
        if job.reschedules >= limit:
            error = format_error(
                ERROR_KIND_RESCHEDULE_LIMIT, f"rescheduled {job.reschedules} times"
            )
            await _finish(
                db,
                job_id,
                worker_id,
                _failed_values(error),
                kind.on_failed if kind else None,
            )
            return Outcome.FAILED
        run_after = await _now(db, clock) + timedelta(seconds=after_seconds)
        values = _released(
            status=STATUS_QUEUED,
            run_after=run_after,
            attempts=Job.attempts - 1,
            reschedules=Job.reschedules + 1,
        )
        await _finish(db, job_id, worker_id, values, None)
    return Outcome.RESCHEDULED


async def release(
    job_id: UUID,
    worker_id: str,
    *,
    session_factory: SessionFactory | None = None,
) -> Outcome:
    """Give the job back unrun (worker shutdown): queued now, attempt returned."""
    async with (session_factory or get_async_session_factory())() as db:
        await _lock_leased(db, job_id, worker_id)
        values = _released(
            status=STATUS_QUEUED, run_after=func.now(), attempts=Job.attempts - 1
        )
        await _finish(db, job_id, worker_id, values, None)
    return Outcome.RELEASED


async def heartbeat(
    job_id: UUID,
    worker_id: str,
    *,
    session_factory: SessionFactory | None = None,
) -> None:
    """Renew the lease (``locked_at = now()``); ``LeaseLostError`` if taken."""
    async with (session_factory or get_async_session_factory())() as db:
        result = await db.execute(
            update(Job)
            .where(
                Job.id == job_id,
                Job.status == STATUS_RUNNING,
                Job.locked_by == worker_id,
            )
            .values(locked_at=func.now(), updated_at=func.now())
            .returning(Job.id)
        )
        renewed = result.scalar_one_or_none()
        await db.commit()
    if renewed is None:
        raise LeaseLostError(job_id, worker_id)
