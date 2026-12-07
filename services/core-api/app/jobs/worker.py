"""The in-process job worker: claim loops that run handlers under a lease.

``JobWorker`` runs ``concurrency`` claim loops (``JOBS_WORKER_CONCURRENCY``).
Each loop claims the next due job, runs it to an outcome, then claims again at
once; when nothing is due it sleeps ``idle_sleep_seconds`` (2 s).

For each claimed job the worker:

1. calls the kind's provider check, if it declares ``needs_provider``; when the
   check fails (or raises) the job is parked ``waiting`` (``no_provider``)
   without calling the handler. Kinds without ``needs_provider`` never wait.
2. re-validates the payload with the kind's model (invalid → failed).
3. runs ``handler(ctx, payload)`` under ``timeout_seconds``, with a heartbeat
   task renewing the lease every ``heartbeat_seconds`` (30 s). A heartbeat that
   finds the lease taken cancels the handler, and no outcome is written over
   the job's new owner.
4. maps the handler's result to an outcome (``app.jobs.outcomes``).

``stop()`` stops claiming, waits ``grace_seconds`` (``JOBS_SHUTDOWN_GRACE_SECONDS``)
for running handlers, then cancels the rest and releases their jobs (queued
again, attempt returned). If shutdown never runs, the lease covers it: the
sweeper re-queues the job once ``locked_at`` is older than the kind's lease.

Logs carry ``job_id``, ``kind``, ``attempt`` and ``error_kind``, never the
payload, the handler's output or an unexpected exception's message. See the
``page-to-story`` OpenSpec change (design D1, D2, Observability).
"""

import asyncio
import logging
import os
import socket
import time
import traceback
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode
from pydantic import BaseModel, ValidationError

from ..adapters.ai import AIProviderError
from ..database import get_async_session_factory
from ..models.job import WAIT_NO_PROVIDER, Job
from . import metrics, outcomes
from .claim import claim_next
from .context import JobContext
from .outcomes import (
    LeaseLostError,
    Outcome,
    PermanentJobError,
    RescheduleJob,
    RetryableJobError,
    SessionFactory,
)
from .registry import JobKind, UnknownJobKindError, get_kind, get_provider_check

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.jobs")

DEFAULT_CONCURRENCY = 2
DEFAULT_GRACE_SECONDS = 20.0
DEFAULT_IDLE_SLEEP_SECONDS = 2.0
DEFAULT_HEARTBEAT_SECONDS = 30.0
DEFAULT_SWEEP_INTERVAL_SECONDS = 60.0
# How long ``stop()`` gives cancelled handlers to unwind and release their
# jobs after the grace period, before it cancels the loops outright.
RELEASE_TIMEOUT_SECONDS = 10.0

ERROR_KIND_TIMEOUT = "timeout"
ERROR_KIND_INVALID_PAYLOAD = "invalid_payload"
ERROR_KIND_UNKNOWN_KIND = "unknown_kind"
ERROR_KIND_UNEXPECTED = "unexpected"
ERROR_KIND_AI_PROVIDER = "ai_provider"

# Not an ``Outcome``: the run ended because another worker holds the job now.
LEASE_LOST = "lease_lost"

# The sweeper (``app.jobs.sweeper.sweep_once``) is a coroutine function the
# worker calls every ``sweep_interval_seconds``; its result is ignored.
Sweep = Callable[[], Awaitable[object]]


def make_worker_id() -> str:
    """``{hostname}:{pid}:{uuid4[:8]}``: unique per worker instance."""
    return f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex[:8]}"


@dataclass
class _Active:
    """A job whose handler is running in this worker."""

    job: Job
    task: "asyncio.Task[None]"
    lease_lost: bool = False
    shutdown: bool = False
    started: float = field(default_factory=time.monotonic)


class JobWorker:
    """Runs claim loops (and the sweeper, when one is set) in this process."""

    def __init__(
        self,
        *,
        concurrency: int = DEFAULT_CONCURRENCY,
        grace_seconds: float = DEFAULT_GRACE_SECONDS,
        idle_sleep_seconds: float = DEFAULT_IDLE_SLEEP_SECONDS,
        heartbeat_seconds: float = DEFAULT_HEARTBEAT_SECONDS,
        session_factory: SessionFactory | None = None,
        worker_id: str | None = None,
        sweep: Sweep | None = None,
        sweep_interval_seconds: float = DEFAULT_SWEEP_INTERVAL_SECONDS,
    ) -> None:
        if concurrency < 1:
            raise ValueError("concurrency must be at least 1")
        self.concurrency = concurrency
        self.grace_seconds = grace_seconds
        self.idle_sleep_seconds = idle_sleep_seconds
        self.heartbeat_seconds = heartbeat_seconds
        self.worker_id = worker_id or make_worker_id()
        # ``app.jobs.sweeper.sweep_once`` in the app; ``start()`` runs it
        # every ``sweep_interval_seconds``.
        self.sweep = sweep
        self.sweep_interval_seconds = sweep_interval_seconds
        self._session_factory = session_factory
        self._stopping = asyncio.Event()
        self._loops: list[asyncio.Task[None]] = []
        self._sweeper: asyncio.Task[None] | None = None
        self._active: dict[UUID, _Active] = {}

    @property
    def running(self) -> bool:
        return bool(self._loops) and not self._stopping.is_set()

    @property
    def sessions(self) -> SessionFactory:
        if self._session_factory is None:
            self._session_factory = get_async_session_factory()
        return self._session_factory

    async def start(self) -> None:
        """Start the claim loops (and the sweeper loop, when one is set)."""
        if self._loops:
            return
        self._stopping = asyncio.Event()
        _ = self.sessions  # resolve the factory before the loops need it
        self._loops = [
            asyncio.create_task(self._claim_loop(), name=f"jobs.loop.{n}")
            for n in range(self.concurrency)
        ]
        if self.sweep is not None:
            self._sweeper = asyncio.create_task(self._sweep_loop(), name="jobs.sweep")
        logger.info(
            "jobs.worker_started",
            extra={"worker_id": self.worker_id, "concurrency": self.concurrency},
        )

    async def stop(self) -> None:
        """Stop claiming, let handlers finish for ``grace_seconds``, then release.

        Handlers still running after the grace period are cancelled and their
        jobs released: queued again at once, with the attempt returned.
        """
        if not self._loops:
            return
        self._stopping.set()
        if self._sweeper is not None:
            self._sweeper.cancel()
            await asyncio.gather(self._sweeper, return_exceptions=True)
            self._sweeper = None

        loops = list(self._loops)
        _, pending = await asyncio.wait(loops, timeout=self.grace_seconds)
        if pending:
            for active in list(self._active.values()):
                active.shutdown = True
                active.task.cancel()
            _, pending = await asyncio.wait(pending, timeout=RELEASE_TIMEOUT_SECONDS)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        self._loops = []
        logger.info("jobs.worker_stopped", extra={"worker_id": self.worker_id})

    # -- loops -----------------------------------------------------------

    async def _idle(self, seconds: float) -> None:
        """Sleep ``seconds``, waking early when ``stop()`` is called."""
        with suppress(TimeoutError):
            async with asyncio.timeout(seconds):
                await self._stopping.wait()

    async def _claim_loop(self) -> None:
        while not self._stopping.is_set():
            try:
                job = await claim_next(self.worker_id, session_factory=self.sessions)
            except Exception:
                logger.exception(
                    "jobs.claim_failed", extra={"worker_id": self.worker_id}
                )
                await self._idle(self.idle_sleep_seconds)
                continue
            if job is None:
                await self._idle(self.idle_sleep_seconds)
                continue
            if self._stopping.is_set():
                # Claimed while stopping: give it straight back.
                await self._release(job, time.monotonic())
                return
            await self.run_job(job)

    async def _sweep_loop(self) -> None:
        assert self.sweep is not None
        while not self._stopping.is_set():
            try:
                await self.sweep()
            except Exception:
                logger.exception(
                    "jobs.sweep_failed", extra={"worker_id": self.worker_id}
                )
            await self._idle(self.sweep_interval_seconds)

    # -- one job ---------------------------------------------------------

    async def run_job(self, job: Job) -> None:
        """Run one job this worker has claimed, through to its outcome."""
        started = time.monotonic()
        with tracer.start_as_current_span("jobs.run") as span:
            span.set_attribute("job.id", str(job.id))
            span.set_attribute("job.kind", job.kind)
            span.set_attribute("job.attempt", job.attempts)
            span.set_attribute("job.priority", job.priority)
            self._log(logging.INFO, "jobs.claimed", job)
            self._observe_queue_wait(job)
            outcome = await self._run(job, started)
            if outcome is not None:
                span.set_attribute("job.outcome", str(outcome))
            if outcome == Outcome.FAILED:
                span.set_status(Status(StatusCode.ERROR))

    async def _run(self, job: Job, started: float) -> str | None:
        try:
            kind = get_kind(job.kind)
        except UnknownJobKindError:
            return await self._fail(job, started, ERROR_KIND_UNKNOWN_KIND, None)

        if kind.needs_provider is not None and not await self._provider_ready(
            kind.needs_provider, job
        ):
            return await self._outcome(
                job,
                started,
                outcomes.wait(
                    job.id,
                    self.worker_id,
                    WAIT_NO_PROVIDER,
                    session_factory=self.sessions,
                ),
                error_kind=WAIT_NO_PROVIDER,
            )

        try:
            payload = kind.payload_model.model_validate(job.payload)
        except ValidationError:
            # The validation error echoes the payload: store only the kind.
            return await self._fail(job, started, ERROR_KIND_INVALID_PAYLOAD, None)

        ctx = JobContext(
            job=job, kind=kind, worker_id=self.worker_id, session_factory=self.sessions
        )
        task = asyncio.create_task(
            self._call_handler(kind, ctx, payload), name=f"jobs.handler.{job.id}"
        )
        active = _Active(job=job, task=task, started=started)
        self._active[job.id] = active
        beat = asyncio.create_task(self._heartbeat_loop(ctx, active))
        try:
            await asyncio.wait({task})
        except asyncio.CancelledError:
            # The loop itself was cancelled: stop the handler, give the job back.
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await self._release(job, started)
            raise
        finally:
            beat.cancel()
            await asyncio.gather(beat, return_exceptions=True)
            self._active.pop(job.id, None)

        return await self._finish(active, started)

    async def _provider_ready(self, name: str, job: Job) -> bool:
        try:
            return bool(await get_provider_check(name)())
        except Exception:
            self._log(
                logging.WARNING,
                "jobs.provider_check_failed",
                job,
                error_kind=WAIT_NO_PROVIDER,
                provider=name,
            )
            return False

    async def _call_handler(
        self, kind: JobKind, ctx: JobContext, payload: BaseModel
    ) -> None:
        async with asyncio.timeout(kind.timeout_seconds):
            await kind.handler(ctx, payload)

    async def _heartbeat_loop(self, ctx: JobContext, active: _Active) -> None:
        while True:
            await asyncio.sleep(self.heartbeat_seconds)
            try:
                await ctx.heartbeat()
            except LeaseLostError:
                active.lease_lost = True
                active.task.cancel()
                return
            except Exception:
                # A missed beat is not fatal: the lease outlasts several.
                self._log(logging.WARNING, "jobs.heartbeat_failed", active.job)

    async def _finish(self, active: _Active, started: float) -> str | None:
        """Map how the handler ended to an outcome."""
        job, task = active.job, active.task
        if active.lease_lost:
            return self._lease_lost(job, started)
        if task.cancelled():
            # Cancelled by ``stop()`` after the grace period (or from outside):
            # give the job back unrun.
            return await self._release(job, started)

        exc = task.exception()
        if exc is None:
            return await self._outcome(
                job,
                started,
                outcomes.succeed(job.id, self.worker_id, session_factory=self.sessions),
            )
        if isinstance(exc, LeaseLostError):
            # The handler's own heartbeat found the lease taken.
            return self._lease_lost(job, started)
        if isinstance(exc, RescheduleJob):
            return await self._outcome(
                job,
                started,
                outcomes.reschedule(
                    job.id,
                    self.worker_id,
                    exc.after_seconds,
                    session_factory=self.sessions,
                ),
                after_seconds=exc.after_seconds,
            )
        if isinstance(exc, TimeoutError):
            return await self._retry(job, started, ERROR_KIND_TIMEOUT, None)
        if isinstance(exc, RetryableJobError):
            return await self._retry(job, started, exc.error_kind, _own_message(exc))
        if isinstance(exc, AIProviderError):
            # The provider's message may echo the request: keep only its code.
            error_kind = f"{ERROR_KIND_AI_PROVIDER}.{exc.code}"
            if exc.retryable:
                return await self._retry(job, started, error_kind, exc.provider)
            return await self._fail(job, started, error_kind, exc.provider)
        if isinstance(exc, PermanentJobError):
            return await self._fail(job, started, exc.error_kind, _own_message(exc))
        # Anything else: the class name only, never ``str(exc)``.
        return await self._fail(
            job,
            started,
            ERROR_KIND_UNEXPECTED,
            type(exc).__name__,
            frames="".join(traceback.format_tb(exc.__traceback__)),
        )

    # -- outcomes --------------------------------------------------------

    async def _retry(
        self, job: Job, started: float, error_kind: str, message: str | None
    ) -> str | None:
        return await self._outcome(
            job,
            started,
            outcomes.retry(
                job.id,
                self.worker_id,
                error_kind,
                message,
                session_factory=self.sessions,
            ),
            error_kind=error_kind,
        )

    async def _fail(
        self,
        job: Job,
        started: float,
        error_kind: str,
        message: str | None,
        *,
        frames: str | None = None,
    ) -> str | None:
        # For an unexpected error, log its class and stack frames (source lines,
        # no values or message) so it can be found without leaking content.
        extra: dict[str, str] = {}
        if frames:
            extra["error_frames"] = frames
        if message and error_kind == ERROR_KIND_UNEXPECTED:
            extra["error_type"] = message
        return await self._outcome(
            job,
            started,
            outcomes.fail(
                job.id,
                self.worker_id,
                error_kind,
                message,
                session_factory=self.sessions,
            ),
            error_kind=error_kind,
            **extra,
        )

    async def _release(self, job: Job, started: float) -> str | None:
        return await self._outcome(
            job,
            started,
            outcomes.release(job.id, self.worker_id, session_factory=self.sessions),
        )

    def _lease_lost(self, job: Job, started: float) -> str:
        self._log(logging.WARNING, "jobs.lease_lost", job)
        self._observe(LEASE_LOST, job, time.monotonic() - started)
        return LEASE_LOST

    async def _outcome(
        self,
        job: Job,
        started: float,
        call: Awaitable[Outcome],
        *,
        error_kind: str | None = None,
        **fields: Any,
    ) -> str | None:
        """Await an outcome write, then log and observe what happened.

        A write that finds the lease taken is logged and ignored. Any other
        error is logged; the job stays ``running`` until its lease expires
        and the sweeper re-queues it.
        """
        try:
            outcome = await call
        except LeaseLostError:
            return self._lease_lost(job, started)
        except Exception:
            logger.exception(
                "jobs.outcome_failed",
                extra=self._fields(job, error_kind=error_kind),
            )
            return None

        duration = time.monotonic() - started
        if outcome == Outcome.FAILED and error_kind is None:
            # ``reschedule`` past ``max_reschedules`` fails the job.
            error_kind = outcomes.ERROR_KIND_RESCHEDULE_LIMIT
        event, level = _EVENTS[outcome]
        self._log(level, event, job, error_kind=error_kind, **fields)
        self._observe(outcome, job, duration)
        return outcome

    def _observe(self, outcome: str, job: Job, duration: float) -> None:
        """Record one finished run: the outcome counter and the duration.

        ``outcome`` is an ``Outcome`` value or ``"lease_lost"``; ``duration``
        is seconds from claim to outcome. Metrics never fail a job.
        """
        label = metrics.OUTCOME_LABELS.get(outcome, outcome)
        try:
            metrics.JOBS_TOTAL.labels(kind=job.kind, outcome=label).inc()
            metrics.JOB_DURATION.labels(kind=job.kind).observe(duration)
        except Exception:
            logger.warning("jobs.metrics_failed", exc_info=True)

    def _observe_queue_wait(self, job: Job) -> None:
        """Creation to first claim, observed on a job's first attempt only.

        A job given back (released, rescheduled) is claimed at attempt 1 again
        and is observed again; its wait then includes the time it was held.
        """
        if job.attempts != 1 or job.created_at is None:
            return
        try:
            created = job.created_at
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            wait = (datetime.now(timezone.utc) - created).total_seconds()
            metrics.JOB_QUEUE_WAIT.labels(kind=job.kind).observe(max(wait, 0.0))
        except Exception:
            logger.warning("jobs.metrics_failed", exc_info=True)

    # -- logging ---------------------------------------------------------

    def _fields(self, job: Job, **fields: Any) -> dict[str, Any]:
        base: dict[str, Any] = {
            "job_id": str(job.id),
            "kind": job.kind,
            "attempt": job.attempts,
            "worker_id": self.worker_id,
        }
        if job.user_id is not None:
            base["user_id"] = str(job.user_id)
        if job.legacy_id is not None:
            base["legacy_id"] = str(job.legacy_id)
        base.update({k: v for k, v in fields.items() if v is not None})
        return base

    def _log(self, level: int, event: str, job: Job, **fields: Any) -> None:
        logger.log(level, event, extra=self._fields(job, **fields))


_EVENTS: dict[Outcome, tuple[str, int]] = {
    Outcome.SUCCEEDED: ("jobs.succeeded", logging.INFO),
    Outcome.RETRIED: ("jobs.retry_scheduled", logging.WARNING),
    Outcome.RESCHEDULED: ("jobs.rescheduled", logging.INFO),
    Outcome.FAILED: ("jobs.failed", logging.ERROR),
    Outcome.WAITING: ("jobs.waiting", logging.INFO),
    Outcome.RELEASED: ("jobs.released", logging.INFO),
}


def _own_message(exc: Exception) -> str | None:
    """The message of a ``RetryableJobError``/``PermanentJobError``.

    Handlers write these themselves and must keep content out of them.
    """
    text = str(exc)
    return text or None
