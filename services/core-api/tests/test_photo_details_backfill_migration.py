"""The migration that queues ``photo.details`` for existing images (photo-intake 3.3).

The SQL lives in module constants of the migration, so the PostgreSQL tests run
exactly what ``alembic upgrade`` runs. The first test runs everywhere and keeps
the hard-coded job values in step with the registered kind. The others need
``TEST_DATABASE_URL`` pointing at a throwaway PostgreSQL database, since the
SQL uses ``gen_random_uuid()`` and a partial-index ``ON CONFLICT``.
"""

import importlib.util
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.jobs import enqueue, get_kind
from app.models.job import Job
from app.models.media import Media
from app.models.user import User
from app.services.photos import details_job  # noqa: F401 - registers the kind
from app.services.photos.queue import (
    PHOTO_DETAILS_KIND,
    PhotoDetailsPayload,
    photo_details_dedupe_key,
)

MIGRATION = (
    Path(__file__).resolve().parent.parent
    / "alembic"
    / "versions"
    / "e5b8c3d0f216_queue_photo_details_for_existing_images.py"
)

needs_postgres = pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL", "").startswith("postgresql"),
    reason="needs TEST_DATABASE_URL pointing at PostgreSQL",
)


def _migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("photo_details_backfill", MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_sql_matches_the_registered_kind() -> None:
    migration = _migration()
    kind = get_kind(PHOTO_DETAILS_KIND)
    sql = migration.QUEUE_EXISTING_IMAGES_SQL

    assert migration.down_revision == "d4a7b2c9e105"
    assert f"'{PHOTO_DETAILS_KIND}'," in sql
    assert f"'{PHOTO_DETAILS_KIND}:' || m.id::text" in sql
    assert f"\n        {kind.priority},\n" in sql
    assert f"\n        {kind.max_attempts},\n" in sql
    assert "ON CONFLICT (dedupe_key) WHERE dedupe_key IS NOT NULL DO NOTHING" in sql
    assert "prepared_at" not in sql


def _media(owner: User, **overrides: object) -> Media:
    created = datetime.now(UTC) - timedelta(days=1)
    values: dict[str, object] = {
        "owner_id": owner.id,
        "filename": "photo.jpg",
        "content_type": "image/jpeg",
        "size_bytes": 10,
        "storage_path": f"users/{owner.id}/{uuid4()}.jpg",
        "created_at": created,
        "confirmed_at": created,
        "prepared_at": created,
    }
    values.update(overrides)
    return Media(**values)


async def _run(db: AsyncSession, sql: str) -> int:
    result = await db.execute(text(sql))
    await db.commit()
    return int(result.rowcount)  # type: ignore[attr-defined]


async def _jobs(db: AsyncSession) -> dict[UUID, Job]:
    rows = (
        (
            await db.execute(
                select(Job)
                .where(Job.kind == PHOTO_DETAILS_KIND)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    return {UUID(job.payload["media_id"]): job for job in rows}


@needs_postgres
@pytest.mark.asyncio
async def test_queues_confirmed_unread_images_once(
    db_session: AsyncSession, test_user: User
) -> None:
    gallery = _media(test_user)
    page = _media(test_user, content_type="IMAGE/PNG", from_capture=True)
    pending = _media(test_user, confirmed_at=None)
    already_read = _media(test_user, details_read_at=datetime.now(UTC))
    recording = _media(
        test_user,
        filename="voice.webm",
        content_type="audio/webm",
        consent={"kind": "self", "version": 1},
    )
    db_session.add_all([gallery, page, pending, already_read, recording])
    await db_session.commit()
    prepared = {m.id: m.prepared_at for m in (gallery, page, already_read)}

    sql = _migration().QUEUE_EXISTING_IMAGES_SQL
    assert await _run(db_session, sql) == 2
    assert await _run(db_session, sql) == 0  # idempotent

    jobs = await _jobs(db_session)
    assert set(jobs) == {gallery.id, page.id}
    for media_id, job in jobs.items():
        assert job.status == "queued"
        assert job.priority == 50
        assert job.max_attempts == 5
        assert job.attempts == 0
        assert job.reschedules == 0
        assert job.user_id == test_user.id
        assert job.legacy_id is None
        assert job.dedupe_key == photo_details_dedupe_key(media_id)
        assert job.payload == {"media_id": str(media_id)}
        assert job.run_after is not None

    # prepared_at is untouched, so existing photos stay visible to members.
    for media in (gallery, page, already_read):
        await db_session.refresh(media)
        assert media.prepared_at == prepared[media.id]


@needs_postgres
@pytest.mark.asyncio
async def test_keeps_an_existing_job_and_matches_enqueue(
    db_session: AsyncSession, test_user: User
) -> None:
    held_back = _media(test_user, prepared_at=None)
    db_session.add(held_back)
    await db_session.commit()
    queued = await enqueue(
        db_session,
        PHOTO_DETAILS_KIND,
        PhotoDetailsPayload(media_id=held_back.id),
        user_id=test_user.id,
        dedupe_key=photo_details_dedupe_key(held_back.id),
    )
    await db_session.commit()

    migration = _migration()
    assert await _run(db_session, migration.QUEUE_EXISTING_IMAGES_SQL) == 0
    assert [job.id for job in (await _jobs(db_session)).values()] == [queued.id]

    # The downgrade spares the job of an image held back by its confirm.
    assert await _run(db_session, migration.REMOVE_QUEUED_JOBS_SQL) == 0
    assert set(await _jobs(db_session)) == {held_back.id}


@needs_postgres
@pytest.mark.asyncio
async def test_downgrade_removes_only_queued_backfill_jobs(
    db_session: AsyncSession, test_user: User
) -> None:
    waiting, finished = _media(test_user), _media(test_user)
    db_session.add_all([waiting, finished])
    await db_session.commit()

    migration = _migration()
    assert await _run(db_session, migration.QUEUE_EXISTING_IMAGES_SQL) == 2
    jobs = await _jobs(db_session)
    jobs[finished.id].status = "succeeded"
    await db_session.commit()

    assert await _run(db_session, migration.REMOVE_QUEUED_JOBS_SQL) == 1
    assert set(await _jobs(db_session)) == {finished.id}
