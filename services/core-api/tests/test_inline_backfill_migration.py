"""The migration that queues ``story.inline_backfill`` (photo-intake D10, task 7.3).

The SQL lives in module constants of the migration, so the PostgreSQL tests run
exactly what ``alembic upgrade`` runs. The first test runs everywhere and keeps
the hard-coded job values in step with the registered kind. The others need
``TEST_DATABASE_URL`` pointing at a throwaway PostgreSQL database, since the
SQL uses ``gen_random_uuid()`` and a partial-index ``ON CONFLICT``.
"""

import importlib.util
import os
from pathlib import Path
from types import ModuleType

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.jobs import enqueue, get_kind
from app.models.job import Job
from app.services.photos.inline_backfill import (
    INLINE_BACKFILL_DEDUPE_KEY,
    INLINE_BACKFILL_KIND,
    InlineBackfillPayload,
)

MIGRATION = (
    Path(__file__).resolve().parent.parent
    / "alembic"
    / "versions"
    / "a7e3c5f9b1d4_queue_story_inline_backfill.py"
)

needs_postgres = pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL", "").startswith("postgresql"),
    reason="needs TEST_DATABASE_URL pointing at PostgreSQL",
)


def _migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("inline_backfill_queue", MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_sql_matches_the_registered_kind() -> None:
    migration = _migration()
    kind = get_kind(INLINE_BACKFILL_KIND)
    sql = migration.QUEUE_INLINE_BACKFILL_SQL

    assert migration.down_revision == "f6c9d4e1a327"
    assert f"'{INLINE_BACKFILL_KIND}'," in sql
    assert f"'{INLINE_BACKFILL_DEDUPE_KEY}'," in sql
    assert f"\n        {kind.priority},\n" in sql
    assert f"\n        {kind.max_attempts},\n" in sql
    assert "'{}'::jsonb" in sql
    assert InlineBackfillPayload.model_validate({}).after_id is None
    assert "ON CONFLICT (dedupe_key) WHERE dedupe_key IS NOT NULL DO NOTHING" in sql

    remove = migration.REMOVE_QUEUED_JOB_SQL
    assert f"dedupe_key = '{INLINE_BACKFILL_DEDUPE_KEY}'" in remove
    assert "status = 'queued'" in remove


async def _run(db: AsyncSession, sql: str) -> int:
    result = await db.execute(text(sql))
    await db.commit()
    return int(result.rowcount)  # type: ignore[attr-defined]


async def _jobs(db: AsyncSession) -> list[Job]:
    rows = await db.execute(
        select(Job)
        .where(Job.kind == INLINE_BACKFILL_KIND)
        .execution_options(populate_existing=True)
    )
    return list(rows.scalars())


@needs_postgres
@pytest.mark.asyncio
async def test_queues_one_job_once(db_session: AsyncSession) -> None:
    sql = _migration().QUEUE_INLINE_BACKFILL_SQL
    assert await _run(db_session, sql) == 1
    assert await _run(db_session, sql) == 0  # idempotent

    [job] = await _jobs(db_session)
    kind = get_kind(INLINE_BACKFILL_KIND)
    assert job.status == "queued"
    assert job.priority == kind.priority
    assert job.max_attempts == kind.max_attempts
    assert job.attempts == 0
    assert job.reschedules == 0
    assert job.user_id is None
    assert job.legacy_id is None
    assert job.dedupe_key == INLINE_BACKFILL_DEDUPE_KEY
    assert job.payload == {}
    assert job.run_after is not None
    # The worker accepts the payload.
    assert kind.payload_model.model_validate(job.payload) == InlineBackfillPayload()


@needs_postgres
@pytest.mark.asyncio
async def test_keeps_an_existing_job(db_session: AsyncSession) -> None:
    queued = await enqueue(
        db_session,
        INLINE_BACKFILL_KIND,
        InlineBackfillPayload(),
        user_id=None,
        dedupe_key=INLINE_BACKFILL_DEDUPE_KEY,
    )
    await db_session.commit()

    assert await _run(db_session, _migration().QUEUE_INLINE_BACKFILL_SQL) == 0
    assert [job.id for job in await _jobs(db_session)] == [queued.id]


@needs_postgres
@pytest.mark.asyncio
async def test_downgrade_removes_only_the_queued_job(db_session: AsyncSession) -> None:
    migration = _migration()
    other = await enqueue(
        db_session,
        INLINE_BACKFILL_KIND,
        InlineBackfillPayload(),
        user_id=None,
        dedupe_key="story.inline_backfill:other",
    )
    await db_session.commit()
    assert await _run(db_session, migration.QUEUE_INLINE_BACKFILL_SQL) == 1

    assert await _run(db_session, migration.REMOVE_QUEUED_JOB_SQL) == 1
    assert [job.id for job in await _jobs(db_session)] == [other.id]

    # A job that has run stays, and upgrading again queues nothing.
    assert await _run(db_session, migration.QUEUE_INLINE_BACKFILL_SQL) == 1
    for job in await _jobs(db_session):
        if job.dedupe_key == INLINE_BACKFILL_DEDUPE_KEY:
            job.status = "succeeded"
    await db_session.commit()
    assert await _run(db_session, migration.REMOVE_QUEUED_JOB_SQL) == 0
    assert await _run(db_session, migration.QUEUE_INLINE_BACKFILL_SQL) == 0
    assert len(await _jobs(db_session)) == 2
