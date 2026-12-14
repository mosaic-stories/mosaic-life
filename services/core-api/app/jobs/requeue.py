"""Run a failed job again, in the caller's transaction.

A failed job still holds its ``dedupe_key``, so a second ``enqueue`` returns the
failed row unchanged. ``requeue`` resets that row to a fresh ``queued`` job
(attempts, reschedules, error and lease cleared, due now) under a row lock, so
a member's "Try again" starts a new run. Like ``enqueue`` it adds to the
caller's session and never commits. See the ``photo-intake`` OpenSpec change
(design D4).
"""

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import func

from ..models.job import STATUS_FAILED, STATUS_QUEUED, Job
from .enqueue import JobEnqueueError


class JobRequeueError(JobEnqueueError):
    """The job is not ``failed`` (or no longer exists), so it cannot be requeued."""


async def requeue(db: AsyncSession, job: Job) -> Job:
    """Reset a ``failed`` job to ``queued`` and return its new state.

    The row is locked and its status read afresh, so a job another transaction
    just changed is judged by what is committed. ``attempts`` and
    ``reschedules`` go back to 0, ``run_after`` to the database's ``now()``, and
    ``last_error``, ``wait_reason``, ``finished_at`` and the lease are cleared,
    as for a job just enqueued. Any other status raises ``JobRequeueError``:
    running work is not interrupted and succeeded work is not repeated.
    """
    current = (
        await db.execute(
            select(Job)
            .where(Job.id == job.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if current is None:
        raise JobRequeueError(f"job {job.id} does not exist")
    if current.status != STATUS_FAILED:
        raise JobRequeueError(
            f"job {job.id} is {current.status}; only a failed job can be requeued"
        )

    stmt = (
        update(Job)
        .where(Job.id == job.id, Job.status == STATUS_FAILED)
        .values(
            status=STATUS_QUEUED,
            attempts=0,
            reschedules=0,
            run_after=func.now(),
            last_error=None,
            wait_reason=None,
            finished_at=None,
            locked_by=None,
            locked_at=None,
            updated_at=func.now(),
        )
        .returning(Job)
        .execution_options(synchronize_session=False, populate_existing=True)
    )
    updated = (await db.execute(stmt)).scalar_one_or_none()
    if updated is None:  # pragma: no cover - the row is locked above
        raise JobRequeueError(f"job {job.id} changed while being requeued")
    return updated
