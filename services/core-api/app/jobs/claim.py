"""Claim the next queued job.

A claim is one short transaction that commits at once. It takes a fixed
transaction-scoped advisory lock, so claims across every core-api task run one
at a time and per-kind ``max_concurrent`` limits are exact. It then marks the
next due job ``running`` under this worker's lease, ordered by ``priority``,
then ``run_after``, then ``created_at``, using ``FOR UPDATE SKIP LOCKED`` so a
row being changed elsewhere (an outcome, the sweeper) is passed over rather
than waited on. Exclusivity during the run comes from the lease, not from a
held lock. See the ``page-to-story`` OpenSpec change (design D1).

Only kinds registered in this process are claimed: during a rolling deploy an
older task must not take a job of a kind only the newer task knows.
"""

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..database import get_async_session_factory
from ..models.job import STATUS_QUEUED, STATUS_RUNNING, Job
from .registry import registered_kinds

# ``pg_advisory_xact_lock(int4, int4)``: the two-key form has its own key space,
# apart from the single-bigint locks taken elsewhere (knowledge.py). 0x6A6F6273
# is "jobs" in ASCII; 1 names the claim.
CLAIM_LOCK_CLASS = 0x6A6F6273
CLAIM_LOCK_ID = 1


async def runnable_kinds(db: AsyncSession) -> list[str]:
    """Registered kinds not already at their ``max_concurrent``."""
    kinds = registered_kinds()
    limited = {
        name: kind.max_concurrent
        for name, kind in kinds.items()
        if kind.max_concurrent is not None
    }
    running: dict[str, int] = {}
    if limited:
        rows = await db.execute(
            select(Job.kind, func.count())
            .where(Job.status == STATUS_RUNNING, Job.kind.in_(list(limited)))
            .group_by(Job.kind)
        )
        running = {kind: int(count) for kind, count in rows.tuples()}
    return sorted(
        name
        for name in kinds
        if name not in limited or running.get(name, 0) < limited[name]
    )


async def claim_next(
    worker_id: str,
    *,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> Job | None:
    """Claim the next due job for ``worker_id`` and return it, or ``None``.

    The returned job is detached from any session and reflects the row as
    claimed: ``status`` is ``running``, ``locked_by`` is ``worker_id`` and
    ``attempts`` already counts this run.
    """
    factory = session_factory or get_async_session_factory()
    async with factory() as db:
        if db.get_bind().dialect.name == "postgresql":
            await db.execute(
                select(func.pg_advisory_xact_lock(CLAIM_LOCK_CLASS, CLAIM_LOCK_ID))
            )
        kinds = await runnable_kinds(db)
        if not kinds:
            await db.commit()
            return None

        next_id = (
            select(Job.id)
            .where(
                Job.status == STATUS_QUEUED,
                Job.run_after <= func.now(),
                Job.kind.in_(kinds),
            )
            .order_by(Job.priority, Job.run_after, Job.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
            .scalar_subquery()
        )
        stmt = (
            update(Job)
            .where(Job.id == next_id)
            .values(
                status=STATUS_RUNNING,
                locked_by=worker_id,
                locked_at=func.now(),
                attempts=Job.attempts + 1,
                updated_at=func.now(),
            )
            .returning(Job)
            .execution_options(synchronize_session=False, populate_existing=True)
        )
        job = (await db.execute(stmt)).scalar_one_or_none()
        if job is not None:
            db.expunge(job)
        await db.commit()

    return job
