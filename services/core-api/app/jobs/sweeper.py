"""The sweeper: lease expiry, provider waits, periodic runs, retention, gauge.

``sweep_once`` is the worker's ``sweep`` hook, run every
``sweep_interval_seconds`` (60 s). Each cycle, in this order:

1. **Expired leases.** A ``running`` job whose ``locked_at`` is older than its
   kind's ``lease_seconds`` is queued again at once with its lease cleared.
   ``attempts`` is not reduced: the claim already counted the run, so
   ``max_attempts`` bounds kills as well as failures. A job that has used its
   last attempt fails instead (``error_kind = lease_expired``) and its kind's
   ``on_failed`` runs in that transaction. Only kinds registered in this
   process are swept: during a rolling deploy another task may run a kind
   this one does not know, with a lease this one cannot judge.
2. **Provider waits.** ``waiting`` jobs (``wait_reason = no_provider``) are
   queued again when their kind's provider check passes. Each provider check
   runs at most once per cycle; a check that raises counts as unavailable.
   Jobs waiting for an ``allowance`` are left for that change to resume.
3. **Periodic jobs.** Each registered periodic job is enqueued once for the
   current window, ``dedupe_key = periodic:{name}:{window_start}``, through
   ``enqueue``'s ``ON CONFLICT`` dedupe, so sweepers in two tasks enqueue it
   once. A run still going from the last window does not overlap the new one:
   periodic kinds have ``max_concurrent=1``, which the claim enforces.
4. **Retention.** ``succeeded`` jobs finished more than 30 days ago, and
   ``failed``/``cancelled`` jobs finished more than 90 days ago, are deleted.
5. **Gauge.** ``core_api_jobs_queued{kind,status}`` is set from a count of the
   table; label pairs no longer present drop to 0. Queued jobs of kinds this
   process does not know are logged (``jobs.unknown_kind_queued``) and left
   queued: a newer task may know them.

Every step is its own short transaction and safe to run from two tasks at
once: row selects use ``FOR UPDATE SKIP LOCKED`` (ignored by SQLite) and
re-check their condition under the lock. Each step's failure is logged and the
next step still runs. Logs carry ids, kinds and counts, never payloads. See
the ``page-to-story`` OpenSpec change (design D1, D2, Observability).
"""

import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode
from sqlalchemy import and_, delete, distinct, func, or_, select, update

from ..database import get_async_session_factory
from ..models.job import (
    STATUS_CANCELLED,
    STATUS_FAILED,
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_SUCCEEDED,
    STATUS_WAITING,
    WAIT_NO_PROVIDER,
    Job,
)
from . import metrics
from .enqueue import enqueue
from .outcomes import SessionFactory, format_error
from .registry import (
    JobKind,
    get_provider_check,
    periodic_kinds,
    registered_kinds,
)

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.jobs")

ERROR_KIND_LEASE_EXPIRED = "lease_expired"
SUCCEEDED_RETENTION = timedelta(days=30)
FAILED_RETENTION = timedelta(days=90)
# Expired leases handled per cycle; the rest wait for the next one.
LEASE_BATCH = 100
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)

# Gauge label pairs this process has set, so vanished pairs can drop to 0.
_gauge_labels: set[tuple[str, str]] = set()


@dataclass
class SweepResult:
    """What one sweep cycle did."""

    now: datetime
    lease_requeued: int = 0
    lease_failed: int = 0
    waiting_requeued: int = 0
    periodic_enqueued: list[str] = field(default_factory=list)
    deleted: int = 0
    # Queued jobs whose kind this process does not know, by kind.
    unknown_kinds: dict[str, int] = field(default_factory=dict)
    # Jobs in the table by (kind, status), as set on the gauge.
    counts: dict[tuple[str, str], int] = field(default_factory=dict)
    # Steps that raised (logged; later steps still ran).
    errors: list[str] = field(default_factory=list)


def periodic_window_start(now: datetime, every: timedelta) -> datetime:
    """``now`` floored to a multiple of ``every`` since the Unix epoch (UTC)."""
    return EPOCH + ((_utc(now) - EPOCH) // every) * every


def periodic_dedupe_key(name: str, window_start: datetime) -> str:
    return f"periodic:{name}:{window_start.isoformat()}"


async def sweep_once(
    session_factory: SessionFactory | None = None,
    *,
    now: datetime | None = None,
) -> SweepResult:
    """Run one sweep cycle and return what it did.

    ``now`` (tests) replaces the database clock for every age comparison and
    for the periodic window. Status changes still stamp the database's
    ``now()`` (``run_after``, ``finished_at``), as the claim compares against it.
    """
    factory = session_factory or get_async_session_factory()
    with tracer.start_as_current_span("jobs.sweep") as span:
        if now is None:
            now = await _database_now(factory)
        result = SweepResult(now=_utc(now))
        steps = (
            ("lease", _expire_leases),
            ("waiting", _resume_waiting),
            ("periodic", _enqueue_periodic),
            ("retention", _apply_retention),
            ("gauge", _count_jobs),
        )
        for name, step in steps:
            try:
                await step(factory, result)
            except Exception:
                result.errors.append(name)
                logger.exception("jobs.sweep_step_failed", extra={"step": name})
        span.set_attribute("jobs.lease_requeued", result.lease_requeued)
        span.set_attribute("jobs.lease_failed", result.lease_failed)
        span.set_attribute("jobs.waiting_requeued", result.waiting_requeued)
        span.set_attribute("jobs.periodic_enqueued", len(result.periodic_enqueued))
        span.set_attribute("jobs.deleted", result.deleted)
        if result.errors:
            span.set_status(Status(StatusCode.ERROR))
    return result


# -- helpers ---------------------------------------------------------------


def _utc(value: datetime) -> datetime:
    """Aware UTC; SQLite returns naive UTC times."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


async def _database_now(factory: SessionFactory) -> datetime:
    async with factory() as db:
        value = (await db.execute(select(func.now()))).scalar_one()
    if not isinstance(value, datetime):  # pragma: no cover - driver specific
        raise TypeError(f"database now() returned {type(value).__name__}")
    return value


def _job_fields(job: Job, **fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "job_id": str(job.id),
        "kind": job.kind,
        "attempt": job.attempts,
    }
    if job.user_id is not None:
        base["user_id"] = str(job.user_id)
    if job.legacy_id is not None:
        base["legacy_id"] = str(job.legacy_id)
    base.update({k: v for k, v in fields.items() if v is not None})
    return base


def _count(kind: str, outcome: str) -> None:
    try:
        metrics.JOBS_TOTAL.labels(kind=kind, outcome=outcome).inc()
    except Exception:
        logger.warning("jobs.metrics_failed", exc_info=True)


# -- 1. expired leases -----------------------------------------------------


async def _expire_leases(factory: SessionFactory, result: SweepResult) -> None:
    kinds = registered_kinds()
    by_lease: dict[int, list[str]] = {}
    for kind in kinds.values():
        by_lease.setdefault(kind.lease_seconds, []).append(kind.name)
    if not by_lease:
        return
    expired = or_(
        *(
            and_(
                Job.kind.in_(sorted(names)),
                Job.locked_at < result.now - timedelta(seconds=lease),
            )
            for lease, names in by_lease.items()
        )
    )
    async with factory() as db:
        candidates = (
            await db.execute(
                select(Job.id, Job.kind, Job.locked_by)
                .where(Job.status == STATUS_RUNNING, expired)
                .order_by(Job.locked_at)
                .limit(LEASE_BATCH)
            )
        ).all()
        await db.rollback()

    for job_id, kind_name, locked_by in candidates:
        kind = kinds[kind_name]
        cutoff = result.now - timedelta(seconds=kind.lease_seconds)
        try:
            outcome = await _expire_one(factory, job_id, locked_by, cutoff, kind)
        except Exception:
            logger.exception(
                "jobs.lease_expiry_failed",
                extra={"job_id": str(job_id), "kind": kind_name},
            )
            continue
        if outcome == STATUS_QUEUED:
            result.lease_requeued += 1
        elif outcome == STATUS_FAILED:
            result.lease_failed += 1


async def _expire_one(
    factory: SessionFactory,
    job_id: UUID,
    locked_by: str | None,
    cutoff: datetime,
    kind: JobKind,
) -> str | None:
    """Re-queue (or fail) one expired job; the new status, or ``None``.

    ``None`` when the job changed since it was listed (finished, heartbeat,
    another sweeper): the row is re-checked under its lock.
    """
    async with factory() as db:
        try:
            job = (
                await db.execute(
                    select(Job)
                    .where(
                        Job.id == job_id,
                        Job.status == STATUS_RUNNING,
                        Job.locked_by == locked_by,
                        Job.locked_at < cutoff,
                    )
                    .with_for_update(skip_locked=True)
                    .execution_options(populate_existing=True)
                )
            ).scalar_one_or_none()
            if job is None:
                await db.rollback()
                return None
            exhausted = job.attempts >= job.max_attempts
            values: dict[str, Any] = {
                "locked_by": None,
                "locked_at": None,
                "updated_at": func.now(),
            }
            if exhausted:
                values.update(
                    status=STATUS_FAILED,
                    wait_reason=None,
                    last_error=format_error(
                        ERROR_KIND_LEASE_EXPIRED,
                        f"lease expired on attempt {job.attempts}",
                    ),
                    finished_at=func.now(),
                )
            else:
                values.update(status=STATUS_QUEUED, run_after=func.now())
            updated = (
                await db.execute(
                    update(Job)
                    .where(Job.id == job_id)
                    .values(**values)
                    .returning(Job)
                    .execution_options(
                        synchronize_session=False, populate_existing=True
                    )
                )
            ).scalar_one()
            if exhausted and kind.on_failed is not None:
                await kind.on_failed(db, updated)
            await db.commit()
        except BaseException:
            await db.rollback()
            raise

    logger.warning(
        "jobs.lease_expired",
        extra=_job_fields(
            updated,
            locked_by=locked_by,
            error_kind=ERROR_KIND_LEASE_EXPIRED,
            requeued=not exhausted,
        ),
    )
    _count(updated.kind, metrics.OUTCOME_LEASE_EXPIRED)
    if exhausted:
        logger.error(
            "jobs.failed",
            extra=_job_fields(updated, error_kind=ERROR_KIND_LEASE_EXPIRED),
        )
        _count(updated.kind, metrics.OUTCOME_FAILED)
        return STATUS_FAILED
    return STATUS_QUEUED


# -- 2. provider waits -----------------------------------------------------


async def _provider_ready(name: str) -> bool:
    try:
        return bool(await get_provider_check(name)())
    except Exception:
        logger.warning(
            "jobs.provider_check_failed",
            extra={"provider": name, "error_kind": WAIT_NO_PROVIDER},
        )
        return False


async def _resume_waiting(factory: SessionFactory, result: SweepResult) -> None:
    async with factory() as db:
        waiting_kinds = (
            (
                await db.execute(
                    select(distinct(Job.kind)).where(
                        Job.status == STATUS_WAITING,
                        Job.wait_reason == WAIT_NO_PROVIDER,
                    )
                )
            )
            .scalars()
            .all()
        )
        await db.rollback()
    if not waiting_kinds:
        return

    kinds = registered_kinds()
    checked: dict[str, bool] = {}
    ready: list[str] = []
    for name in sorted(waiting_kinds):
        kind = kinds.get(name)
        if kind is None:
            continue  # another task's kind: it resumes them
        provider = kind.needs_provider
        if provider is not None and provider not in checked:
            checked[provider] = await _provider_ready(provider)
        if provider is None or checked[provider]:
            ready.append(name)
    if not ready:
        return

    async with factory() as db:
        try:
            locked = (
                select(Job.id)
                .where(
                    Job.status == STATUS_WAITING,
                    Job.wait_reason == WAIT_NO_PROVIDER,
                    Job.kind.in_(ready),
                )
                .with_for_update(skip_locked=True)
            )
            ids = list((await db.execute(locked)).scalars().all())
            resumed: Counter[str] = Counter()
            if ids:
                rows = await db.execute(
                    update(Job)
                    .where(Job.id.in_(ids), Job.status == STATUS_WAITING)
                    .values(
                        status=STATUS_QUEUED,
                        wait_reason=None,
                        run_after=func.now(),
                        updated_at=func.now(),
                    )
                    .returning(Job.kind)
                    .execution_options(synchronize_session=False)
                )
                resumed.update(rows.scalars().all())
            await db.commit()
        except BaseException:
            await db.rollback()
            raise

    for name, count in sorted(resumed.items()):
        logger.info("jobs.waiting_requeued", extra={"kind": name, "count": count})
    result.waiting_requeued += sum(resumed.values())


# -- 3. periodic jobs ------------------------------------------------------


async def _enqueue_periodic(factory: SessionFactory, result: SweepResult) -> None:
    for kind in periodic_kinds():
        assert kind.every is not None
        window_start = periodic_window_start(result.now, kind.every)
        key = periodic_dedupe_key(kind.name, window_start)
        with tracer.start_as_current_span("jobs.periodic.enqueue") as span:
            span.set_attribute("job.kind", kind.name)
            span.set_attribute("job.window_start", window_start.isoformat())
            try:
                job = await _enqueue_window(factory, kind.name, key)
            except Exception:
                span.set_status(Status(StatusCode.ERROR))
                logger.exception(
                    "jobs.periodic_enqueue_failed", extra={"kind": kind.name}
                )
                continue
        if job is not None:
            result.periodic_enqueued.append(kind.name)
            logger.info(
                "jobs.periodic_enqueued",
                extra={
                    "job_id": str(job.id),
                    "kind": kind.name,
                    "window_start": window_start.isoformat(),
                },
            )


async def _enqueue_window(factory: SessionFactory, name: str, key: str) -> Job | None:
    """Enqueue this window's run; ``None`` when it already exists.

    Two sweepers racing past the existence check both reach ``enqueue``, whose
    ``ON CONFLICT DO NOTHING`` leaves one row; both then report it enqueued.
    """
    async with factory() as db:
        try:
            exists = (
                await db.execute(select(Job.id).where(Job.dedupe_key == key))
            ).scalar_one_or_none()
            if exists is not None:
                await db.rollback()
                return None
            job = await enqueue(db, name, {}, user_id=None, dedupe_key=key)
            await db.commit()
        except BaseException:
            await db.rollback()
            raise
    return job


# -- 4. retention ----------------------------------------------------------


async def _apply_retention(factory: SessionFactory, result: SweepResult) -> None:
    # ``cancelled`` may be set without ``finished_at``: fall back to the last
    # change.
    finished = func.coalesce(Job.finished_at, Job.updated_at)
    rules = (
        (Job.status == STATUS_SUCCEEDED, SUCCEEDED_RETENTION),
        (Job.status.in_((STATUS_FAILED, STATUS_CANCELLED)), FAILED_RETENTION),
    )
    deleted = 0
    async with factory() as db:
        try:
            for status, keep in rules:
                gone = await db.execute(
                    delete(Job)
                    .where(status, finished < result.now - keep)
                    .returning(Job.id)
                )
                deleted += len(gone.scalars().all())
            await db.commit()
        except BaseException:
            await db.rollback()
            raise
    if deleted:
        logger.info("jobs.retention_deleted", extra={"count": deleted})
    result.deleted += deleted


# -- 5. gauge and unknown kinds --------------------------------------------


async def _count_jobs(factory: SessionFactory, result: SweepResult) -> None:
    async with factory() as db:
        rows = (
            await db.execute(
                select(Job.kind, Job.status, func.count()).group_by(
                    Job.kind, Job.status
                )
            )
        ).tuples()
        counts = {(kind, status): int(n) for kind, status, n in rows}
        await db.rollback()
    result.counts = counts

    for kind, status in _gauge_labels - counts.keys():
        metrics.JOBS_QUEUED.labels(kind=kind, status=status).set(0)
    for (kind, status), n in counts.items():
        metrics.JOBS_QUEUED.labels(kind=kind, status=status).set(n)
    _gauge_labels.update(counts)

    known = registered_kinds()
    unknown = {
        kind: n
        for (kind, status), n in counts.items()
        if status == STATUS_QUEUED and kind not in known
    }
    result.unknown_kinds = unknown
    if unknown:
        logger.warning(
            "jobs.unknown_kind_queued",
            extra={"counts": dict(sorted(unknown.items()))},
        )
