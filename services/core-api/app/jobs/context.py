"""What a handler receives about the job it runs.

Handlers are registered as ``async def handler(ctx: JobContext, payload)``.
They may call ``ctx.heartbeat()`` between long steps and
``ctx.reschedule(after_seconds)`` to run again later. Ending the run (success,
retry, failure, waiting) is the worker's job: it maps the handler's return or
exception to an outcome in ``app.jobs.outcomes``.
"""

from dataclasses import dataclass
from typing import NoReturn
from uuid import UUID

from ..models.job import Job
from . import outcomes
from .registry import JobKind


@dataclass(frozen=True)
class JobContext:
    """The claimed job, its kind, and this worker's lease on it."""

    job: Job
    kind: JobKind
    worker_id: str
    session_factory: outcomes.SessionFactory

    @property
    def job_id(self) -> UUID:
        return self.job.id

    @property
    def attempt(self) -> int:
        """This run's attempt number (1 for the first run)."""
        return self.job.attempts

    async def heartbeat(self) -> None:
        """Renew the lease; raises ``LeaseLostError`` if it was taken."""
        await outcomes.heartbeat(
            self.job_id, self.worker_id, session_factory=self.session_factory
        )

    def reschedule(self, after_seconds: float) -> NoReturn:
        """Stop this run and run again after ``after_seconds``.

        Raises ``RescheduleJob``; the worker returns the attempt and queues
        the job. Past the kind's ``max_reschedules`` the job fails.
        """
        raise outcomes.RescheduleJob(after_seconds)
