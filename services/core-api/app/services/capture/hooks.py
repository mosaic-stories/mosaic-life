"""Capture status follows its job: the shared ``on_waiting``/``on_failed`` hooks.

Every capture kind registers these with its job kind. They run inside the
job's own status transaction (``jobs.outcomes``), so a capture's status always
matches its job's. The job's payload names the capture (``capture_id``).

A hook changes the capture only while the job is still the capture's current
job (``captures.job_id``) and the capture is not ``ready``: a draft already
made, by reading or by hand, is never undone, and a superseded job never
speaks for a retried capture. See the ``page-to-story`` OpenSpec change
(design D7).
"""

from __future__ import annotations

import logging
from uuid import UUID

from sqlalchemy import func, update
from sqlalchemy.ext.asyncio import AsyncSession

from ...models.capture import STATUS_FAILED, STATUS_READY, STATUS_WAITING, Capture
from ...models.job import Job

logger = logging.getLogger(__name__)


def _capture_id(job: Job) -> UUID | None:
    raw = (job.payload or {}).get("capture_id")
    try:
        return UUID(str(raw)) if raw is not None else None
    except (ValueError, TypeError):  # fmt: skip
        return None


async def _set_status(db: AsyncSession, job: Job, status: str) -> None:
    capture_id = _capture_id(job)
    if capture_id is None:
        logger.warning(
            "capture.hook_without_capture",
            extra={"job_id": str(job.id), "kind": job.kind},
        )
        return
    await db.execute(
        update(Capture)
        .where(
            Capture.id == capture_id,
            Capture.job_id == job.id,
            Capture.status != STATUS_READY,
        )
        .values(status=status, updated_at=func.now())
        .execution_options(synchronize_session=False)
    )


async def capture_on_waiting(db: AsyncSession, job: Job) -> None:
    """The capture's job is waiting for a provider: show ``waiting``."""
    await _set_status(db, job, STATUS_WAITING)


async def capture_on_failed(db: AsyncSession, job: Job) -> None:
    """The capture's job failed for good: show ``failed``."""
    await _set_status(db, job, STATUS_FAILED)
