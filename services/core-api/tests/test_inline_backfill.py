"""The one-shot ``story.inline_backfill`` job (photo-intake D10, task 7.3).

The job walks stories by id in batches, runs the on-save rule
(``sync_inline_attachments``) on each, moves the cursor in its payload in the
same transaction, and reschedules itself after each full batch. The tests drive
it through the real worker path (``claim_next`` and ``JobWorker.run_job``) with
a small batch size, under the world tripwire.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from uuid import UUID

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.jobs import JobContext, LeaseLostError, claim_next, enqueue, get_kind
from app.jobs.worker import JobWorker
from app.models.job import Job
from app.models.media import Media
from app.models.story import Story
from app.models.story_attachment import StoryAttachment
from app.models.world import WorldChange
from app.services.media_access import can_read_media
from app.services.photos import inline_backfill
from app.services.photos.inline_backfill import (
    INLINE_BACKFILL_DEDUPE_KEY,
    INLINE_BACKFILL_KIND,
    InlineBackfillPayload,
)
from tests.photo_details_support import job_sessions
from tests.test_inline_images import Scene, _api, _img, _media, _scene
from tests.test_media_access import _legacy, _member, _story, _user
from tests.world_tripwire import track_media_models

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("story_tripwire")]

WORKER = "inline-backfill-test:1:feedface"
PAST = datetime(2020, 1, 1, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _track_attachments(story_tripwire) -> None:  # noqa: ANN001
    """Attachment writes must note a change in the story's legacies."""
    track_media_models(story_tripwire)


def _worker(engine: AsyncEngine) -> JobWorker:
    return JobWorker(
        session_factory=job_sessions(engine),
        idle_sleep_seconds=0.01,
        heartbeat_seconds=60,
        grace_seconds=0.05,
        concurrency=1,
        worker_id=WORKER,
    )


async def _queue(db: AsyncSession, *, dedupe_key: str | None = None) -> UUID:
    job = await enqueue(
        db,
        INLINE_BACKFILL_KIND,
        InlineBackfillPayload(),
        user_id=None,
        dedupe_key=dedupe_key,
    )
    await db.commit()
    return job.id


async def _run_once(engine: AsyncEngine) -> UUID | None:
    """Claim and run one queued job; None when none is queued.

    A rescheduled job is due at once (``reschedule(0)``); the test makes that
    hold on SQLite too, whose ``now()`` has whole-second resolution.
    """
    sessions = job_sessions(engine)
    async with sessions() as db:
        await db.execute(
            update(Job)
            .where(Job.kind == INLINE_BACKFILL_KIND, Job.status == "queued")
            .values(run_after=PAST)
        )
        await db.commit()
    job = await claim_next(WORKER, session_factory=sessions)
    if job is None:
        return None
    assert job.kind == INLINE_BACKFILL_KIND, job.kind
    await _worker(engine).run_job(job)
    return job.id


async def _run_all(engine: AsyncEngine) -> int:
    runs = 0
    while await _run_once(engine) is not None:
        runs += 1
        assert runs < 100, "the backfill never finished"
    return runs


async def _job(db: AsyncSession, job_id: UUID) -> Job:
    job = (
        await db.execute(
            select(Job)
            .where(Job.id == job_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    return job


async def _attached(db: AsyncSession, story_id: UUID) -> set[UUID]:
    rows = await db.execute(
        select(StoryAttachment.media_id).where(StoryAttachment.story_id == story_id)
    )
    return set(rows.scalars())


async def _attachment_count(db: AsyncSession) -> int:
    return int(
        (await db.execute(select(func.count(StoryAttachment.media_id)))).scalar_one()
    )


async def _with_photo(db: AsyncSession, scene: Scene, story: Story) -> Media:
    """Put one of the author's own photos inline in *story*'s body."""
    photo = await _media(db, scene.author)
    story.content = f"Once upon a time.\n\n{_img(_api(photo.id))}"
    await db.flush()
    return photo


def _batches(caplog: pytest.LogCaptureFixture) -> list[tuple[int, int, int]]:
    return [
        (r.stories, r.attached, r.skipped)  # type: ignore[attr-defined]
        for r in caplog.records
        if r.getMessage() == "story.inline_backfill.batch"
    ]


async def test_kind_is_registered_as_designed() -> None:
    kind = get_kind(INLINE_BACKFILL_KIND)
    assert kind.priority == 70
    assert kind.max_concurrent == 1
    assert kind.needs_provider is None
    assert kind.payload_model is InlineBackfillPayload
    assert INLINE_BACKFILL_DEDUPE_KEY == "story.inline_backfill:v1"
    # The migration's empty payload starts at the first story.
    assert InlineBackfillPayload.model_validate({}).after_id is None


async def test_walks_in_batches_with_a_cursor(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
    story_tripwire,  # noqa: ANN001
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(inline_backfill, "BATCH_SIZE", 2)
    with story_tripwire.paused():
        scene = await _scene(db_session)
        stories = [scene.story] + [
            await _story(db_session, author=scene.author, legacy=scene.legacy)
            for _ in range(4)
        ]
        photos = {s.id: await _with_photo(db_session, scene, s) for s in stories}
        await db_session.commit()
        job_id = await _queue(db_session, dedupe_key=INLINE_BACKFILL_DEDUPE_KEY)
    ordered = sorted(s.id for s in stories)

    caplog.set_level(logging.INFO, logger=inline_backfill.__name__)
    assert await _run_once(db_engine) == job_id

    # One batch: the first two stories by id, and the cursor after them.
    job = await _job(db_session, job_id)
    assert job.status == "queued"
    assert job.reschedules == 1
    assert job.attempts == 0
    assert job.payload == {"after_id": str(ordered[1])}
    for index, story_id in enumerate(ordered):
        expected = {photos[story_id].id} if index < 2 else set()
        assert await _attached(db_session, story_id) == expected

    # The rest: a full batch, then a short one that ends the job.
    assert await _run_all(db_engine) == 2
    job = await _job(db_session, job_id)
    assert job.status == "succeeded"
    assert job.reschedules == 2
    assert job.payload == {"after_id": str(ordered[4])}
    for story_id in ordered:
        assert await _attached(db_session, story_id) == {photos[story_id].id}
    assert _batches(caplog) == [(2, 2, 0), (2, 2, 0), (1, 1, 0)]

    # Each attachment noted story.updated in the story's legacy.
    noted = set(
        (
            await db_session.execute(
                select(WorldChange.ref_id).where(
                    WorldChange.legacy_id == scene.legacy.id,
                    WorldChange.kind == "story.updated",
                )
            )
        ).scalars()
    )
    assert set(ordered) <= noted


async def test_a_full_last_batch_ends_with_an_empty_one(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
    story_tripwire,  # noqa: ANN001
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(inline_backfill, "BATCH_SIZE", 2)
    with story_tripwire.paused():
        scene = await _scene(db_session)
        await _story(db_session, author=scene.author, legacy=scene.legacy)
        await db_session.commit()
        job_id = await _queue(db_session)

    caplog.set_level(logging.INFO, logger=inline_backfill.__name__)
    assert await _run_all(db_engine) == 2
    job = await _job(db_session, job_id)
    assert job.status == "succeeded"
    assert _batches(caplog) == [(2, 0, 0), (0, 0, 0)]


async def test_applies_the_attach_rule_and_never_detaches(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
    story_tripwire,  # noqa: ANN001
    caplog: pytest.LogCaptureFixture,
) -> None:
    with story_tripwire.paused():
        scene = await _scene(db_session)
        own = await _media(db_session, scene.author)
        gallery = await _media(db_session, scene.other, galleries=(scene.legacy,))
        private = await _media(db_session, scene.other)
        kept = await _media(db_session, scene.author)
        # Attached earlier and since removed from the body: it stays.
        db_session.add(
            StoryAttachment(
                story_id=scene.story.id,
                media_id=kept.id,
                role="illustration",
                position=0,
                added_by=scene.author.id,
            )
        )
        scene.story.content = "\n\n".join(
            _img(_api(m.id)) for m in (own, gallery, private)
        )
        await db_session.commit()
        await _queue(db_session)

    caplog.set_level(logging.INFO, logger=inline_backfill.__name__)
    assert await _run_all(db_engine) == 1

    assert await _attached(db_session, scene.story.id) == {
        kept.id,
        own.id,
        gallery.id,
    }
    assert _batches(caplog) == [(1, 2, 1)]


async def test_a_second_run_adds_nothing(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
    story_tripwire,  # noqa: ANN001
    caplog: pytest.LogCaptureFixture,
) -> None:
    with story_tripwire.paused():
        scene = await _scene(db_session)
        await _with_photo(db_session, scene, scene.story)
        await db_session.commit()
        await _queue(db_session)
    await _run_all(db_engine)
    count = await _attachment_count(db_session)
    changes = int(
        (await db_session.execute(select(func.count(WorldChange.id)))).scalar_one()
    )
    assert count == 1

    with story_tripwire.paused():
        await _queue(db_session)
    caplog.set_level(logging.INFO, logger=inline_backfill.__name__)
    assert await _run_all(db_engine) == 1

    assert await _attachment_count(db_session) == count
    assert _batches(caplog) == [(1, 0, 0)]
    # Nothing attached, so nothing noted.
    assert (
        int((await db_session.execute(select(func.count(WorldChange.id)))).scalar_one())
        == changes
    )


async def test_inline_photo_opens_for_a_reader_only_after_the_run(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
    story_tripwire,  # noqa: ANN001
) -> None:
    """A member who reads the story but no gallery reaches the author's photo."""
    with story_tripwire.paused():
        author = await _user(db_session, "author")
        reader = await _user(db_session, "reader")
        legacy = await _legacy(db_session, "Backfill", author)
        await _member(db_session, legacy, reader, "admirer")
        story = await _story(
            db_session, author=author, legacy=legacy, visibility="public"
        )
        photo = await _media(db_session, author)  # in no gallery
        story.content = _img(_api(photo.id))
        await db_session.commit()
        await _queue(db_session)

    before, _ = await can_read_media(db_session, photo, reader.id)
    await _run_all(db_engine)
    after, _ = await can_read_media(db_session, photo, reader.id)

    assert (before, after) == (False, True)


async def test_a_lost_lease_commits_nothing(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
    story_tripwire,  # noqa: ANN001
) -> None:
    with story_tripwire.paused():
        scene = await _scene(db_session)
        await _with_photo(db_session, scene, scene.story)
        await db_session.commit()
        job_id = await _queue(db_session)
    job = await claim_next(WORKER, session_factory=job_sessions(db_engine))
    assert job is not None and job.id == job_id

    # Another worker took the job over (the sweeper re-queued a stale lease).
    stale = JobContext(
        job=job,
        kind=get_kind(INLINE_BACKFILL_KIND),
        worker_id="someone-else:1:00000000",
        session_factory=job_sessions(db_engine),
    )
    with pytest.raises(LeaseLostError):
        await inline_backfill._run_batch(stale, None)

    assert await _attachment_count(db_session) == 0
    assert (await _job(db_session, job_id)).payload == {"after_id": None}

    # The job's real owner then does the batch in full.
    await _worker(db_engine).run_job(job)
    assert await _attachment_count(db_session) == 1
    assert (await _job(db_session, job_id)).status == "succeeded"
