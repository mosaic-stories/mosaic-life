"""The ``page.read`` job (page-to-story design D4, D6, D7, D8; task 8.3).

Jobs run through the real worker path (``claim_next`` and
``JobWorker.run_job``) against the test database, with a fake LLM provider and
the local storage adapter. Each page image has its own width, so the fake
knows which page it was given after preparation.
"""

from __future__ import annotations

import io
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from PIL import Image
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from unittest.mock import AsyncMock, patch

from app.adapters.ai import (
    AIProviderError,
    GenerateMessage,
    GenerateResult,
    ImagePart,
    Usage,
)
from app.config import get_settings
from app.jobs import JobContext, claim_next, get_kind, get_provider_check
from app.jobs.sweeper import sweep_once
from app.jobs.worker import JobWorker
from app.models.ai_usage import AIUsageEvent
from app.models.capture import (
    STATUS_FAILED,
    STATUS_PENDING,
    STATUS_READY,
    STATUS_WAITING,
    STATUS_WORKING,
    Capture,
    CaptureMedia,
)
from app.models.derived_text import KIND_TRANSCRIPTION, DerivedText
from app.models.job import (
    STATUS_FAILED as JOB_FAILED,
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_SUCCEEDED,
    STATUS_WAITING as JOB_WAITING,
    WAIT_NO_PROVIDER,
    Job,
)
from app.models.legacy import Legacy
from app.models.media import Media
from app.models.story import Story
from app.models.story_attachment import StoryAttachment
from app.models.user import User
from app.services.capture import draft as draft_module, page_read
from app.services.capture.removal import delete_captures
from app.services.capture.page_read import (
    PAGE_READING_SYSTEM_PROMPT,
    PageReadPayload,
    read_pages,
    split_language,
)
from app.services.capture.tidy import TidyResult, page_tidy
from app.services.media import delete_media
from tests.test_media_access import _legacy, _user
from tests.world_tripwire import WorldTripwire

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("media_tripwire", "story_tripwire"),
]

Sessions = async_sessionmaker[AsyncSession]

T0 = datetime(2020, 1, 1, tzinfo=UTC)
WORKER = "host:1:aaaaaaaa"
OTHER = "host:2:bbbbbbbb"
SECRET = "Dearest Margaret, the letter text"

PAGES = [
    "Dear Ruth,\nthe war is over and I am coming\nhome.",
    "The boys send their love. We sail on Tues-\nday.",
    "Your loving\nfather",
]
BODY = (
    "Dear Ruth, the war is over and I am coming home.\n\n"
    "The boys send their love. We sail on Tuesday.\n\n"
    "Your loving father"
)


class Killed(BaseException):
    """The task died mid-call: nothing after it runs, no outcome is written."""


class FakeReader:
    """An LLM provider that reads pages by the image's width."""

    supports_images = True

    def __init__(self, texts: list[str]) -> None:
        self.texts = texts
        self.calls: list[int] = []
        self.fail_on: dict[int, BaseException] = {}
        self.requests: list[dict[str, Any]] = []

    async def generate(
        self,
        messages: list[GenerateMessage],
        system_prompt: str,
        model_id: str,
        max_tokens: int = 1024,
    ) -> GenerateResult:
        image = messages[0].content[0]
        assert isinstance(image, ImagePart)
        assert image.media_type == "image/jpeg"
        with Image.open(io.BytesIO(image.data)) as opened:
            page = (opened.width - 100) // 10
        self.calls.append(page)
        self.requests.append(
            {
                "system_prompt": system_prompt,
                "model_id": model_id,
                "max_tokens": max_tokens,
            }
        )
        error = self.fail_on.pop(page, None)
        if error is not None:
            raise error
        return GenerateResult(
            text=f"en\n{self.texts[page]}\n",
            usage=Usage(input_tokens=1000 + page, output_tokens=50 + page),
            provider="fake",
            model="fake-sonnet",
        )


@pytest.fixture
def sessions(db_engine: AsyncEngine) -> Sessions:
    return async_sessionmaker(
        bind=db_engine, class_=AsyncSession, autoflush=False, expire_on_commit=False
    )


@pytest.fixture(autouse=True)
def no_indexing() -> Iterator[AsyncMock]:
    """Indexing after the draft commits, without a background session."""

    async def _no_db() -> AsyncIterator[object]:
        yield object()

    with (
        patch.object(draft_module, "get_db_for_background", _no_db),
        patch.object(
            draft_module, "index_story_chunks", new_callable=AsyncMock
        ) as index,
    ):
        yield index


@pytest.fixture
def reader(monkeypatch: pytest.MonkeyPatch) -> FakeReader:
    fake = FakeReader(list(PAGES))
    registry = SimpleNamespace(get_llm_provider=lambda region=None: fake)
    monkeypatch.setattr(page_read, "get_provider_registry", lambda: registry)
    return fake


@pytest.fixture(autouse=True)
def reading_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "page_reading_enabled", True)


def _image(page: int) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (100 + 10 * page, 60), "white").save(out, format="PNG")
    return out.getvalue()


async def _scene(
    sessions: Sessions, texts: list[str] | None = None, *, pages: int = 3
) -> tuple[User, Legacy, Capture, list[Media], Job]:
    """A member's capture of ``pages`` stored pages and its queued job."""
    root = Path(get_settings().local_media_path)
    async with sessions() as db:
        author = await _user(db, "author")
        legacy = await _legacy(db, "Legacy", author)
        media: list[Media] = []
        for page in range(pages):
            path = f"user/{author.id}/{uuid4()}.png"
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_bytes(_image(page))
            item = Media(
                owner_id=author.id,
                filename=f"page-{page}.png",
                content_type="image/png",
                size_bytes=1024,
                storage_path=path,
                confirmed_at=datetime.now(UTC),
                prepared_at=datetime.now(UTC),
                upload_legacy_id=legacy.id,
            )
            db.add(item)
            await db.flush()
            media.append(item)
        capture = Capture(
            legacy_id=legacy.id, user_id=author.id, kind="page", status=STATUS_PENDING
        )
        db.add(capture)
        await db.flush()
        # Reverse the insert order to prove ``position`` decides the order.
        for position, item in reversed(list(enumerate(media))):
            db.add(
                CaptureMedia(capture_id=capture.id, media_id=item.id, position=position)
            )
        job = Job(
            kind="page.read",
            status=STATUS_QUEUED,
            priority=10,
            payload={"capture_id": str(capture.id)},
            attempts=0,
            max_attempts=5,
            reschedules=0,
            run_after=T0,
            created_at=T0,
            updated_at=T0,
            user_id=author.id,
            legacy_id=legacy.id,
        )
        db.add(job)
        await db.flush()
        capture.job_id = job.id
        await db.commit()
    return author, legacy, capture, media, job


def _worker(sessions: Sessions) -> JobWorker:
    return JobWorker(
        session_factory=sessions,
        idle_sleep_seconds=0.01,
        heartbeat_seconds=60,
        grace_seconds=0.05,
        concurrency=1,
        worker_id=WORKER,
    )


async def _claim_and_run(sessions: Sessions, job_id: UUID) -> None:
    worker = _worker(sessions)
    job = await claim_next(worker.worker_id, session_factory=sessions)
    assert job is not None and job.id == job_id
    await worker.run_job(job)


async def _due_now(sessions: Sessions, job_id: UUID) -> None:
    async with sessions() as db:
        await db.execute(update(Job).where(Job.id == job_id).values(run_after=T0))
        await db.commit()


async def _get(sessions: Sessions, model: type[Any], key: Any) -> Any:
    async with sessions() as db:
        row = await db.get(model, key)
        assert row is not None
        return row


async def _all(sessions: Sessions, model: type[Any]) -> list[Any]:
    async with sessions() as db:
        return list((await db.execute(select(model))).scalars().all())


async def _count(sessions: Sessions, model: type[Any]) -> int:
    async with sessions() as db:
        return int(
            (await db.execute(select(func.count()).select_from(model))).scalar_one()
        )


async def _assert_drafted(
    sessions: Sessions, capture: Capture, media: list[Media], author: User
) -> Story:
    current = await _get(sessions, Capture, capture.id)
    assert current.status == STATUS_READY
    stories = await _all(sessions, Story)
    assert len(stories) == 1
    (story,) = stories
    assert current.story_id == story.id
    assert story.author_id == author.id
    assert story.status == "draft"
    assert story.visibility == "private"
    assert story.content == BODY
    async with sessions() as db:
        sources = (
            (
                await db.execute(
                    select(StoryAttachment)
                    .where(StoryAttachment.story_id == story.id)
                    .order_by(StoryAttachment.position)
                )
            )
            .scalars()
            .all()
        )
    assert [(a.media_id, a.role, a.position) for a in sources] == [
        (m.id, "source", n) for n, m in enumerate(media)
    ]
    return story


class TestReading:
    async def test_three_pages_become_one_draft(
        self, sessions: Sessions, reader: FakeReader
    ) -> None:
        author, legacy, capture, media, job = await _scene(sessions)

        await _claim_and_run(sessions, job.id)

        assert (await _get(sessions, Job, job.id)).status == STATUS_SUCCEEDED
        await _assert_drafted(sessions, capture, media, author)
        assert reader.calls == [0, 1, 2]
        assert {r["model_id"] for r in reader.requests} == {"claude-sonnet-5-5"}
        assert {r["max_tokens"] for r in reader.requests} == {4096}
        assert reader.requests[0]["system_prompt"] == PAGE_READING_SYSTEM_PROMPT

        texts = {t.media_id: t for t in await _all(sessions, DerivedText)}
        assert len(texts) == 3
        for page, item in enumerate(media):
            text = texts[item.id]
            assert text.kind == KIND_TRANSCRIPTION
            assert text.text == PAGES[page]
            assert text.language == "en"
            assert (text.provider, text.model) == ("fake", "fake-sonnet")
            assert text.requested_by_user_id == author.id
            assert text.job_id == job.id

        usage = sorted(await _all(sessions, AIUsageEvent), key=lambda u: u.input_tokens)
        assert [
            (u.operation, u.images, u.input_tokens, u.output_tokens) for u in usage
        ] == [("page.read", 1, 1000 + n, 50 + n) for n in range(3)]
        assert {(u.user_id, u.legacy_id, u.job_id) for u in usage} == {
            (author.id, legacy.id, job.id)
        }
        assert {(u.provider, u.model) for u in usage} == {("fake", "fake-sonnet")}

    async def test_a_kill_after_page_two_then_a_retry_reads_only_page_three(
        self, sessions: Sessions, reader: FakeReader
    ) -> None:
        author, _, capture, media, job = await _scene(sessions)
        reader.fail_on[2] = Killed()

        # The task dies while page 3 is being read: no outcome is written.
        claimed = await claim_next(WORKER, session_factory=sessions)
        assert claimed is not None and claimed.id == job.id
        ctx = JobContext(
            job=claimed,
            kind=get_kind("page.read"),
            worker_id=WORKER,
            session_factory=sessions,
        )
        with pytest.raises(Killed):
            await read_pages(ctx, PageReadPayload(capture_id=capture.id))
        assert (await _get(sessions, Job, job.id)).status == STATUS_RUNNING
        assert (await _get(sessions, Capture, capture.id)).status == STATUS_WORKING
        assert await _count(sessions, DerivedText) == 2
        assert await _count(sessions, AIUsageEvent) == 2

        # The lease lapses; the sweeper re-queues it and another run finishes.
        async with sessions() as db:
            await db.execute(
                update(Job)
                .where(Job.id == job.id)
                .values(locked_at=datetime.now(UTC) - timedelta(minutes=5))
            )
            await db.commit()
        assert (await sweep_once(sessions)).lease_requeued == 1
        await _due_now(sessions, job.id)
        await _claim_and_run(sessions, job.id)

        assert reader.calls == [0, 1, 2, 2]
        assert (await _get(sessions, Job, job.id)).status == STATUS_SUCCEEDED
        await _assert_drafted(sessions, capture, media, author)
        texts = await _all(sessions, DerivedText)
        assert sorted(t.media_id for t in texts) == sorted(m.id for m in media)
        assert await _count(sessions, AIUsageEvent) == 3

    async def test_a_rerun_after_the_draft_does_nothing(
        self, sessions: Sessions, reader: FakeReader
    ) -> None:
        _, _, capture, _, job = await _scene(sessions)
        await _claim_and_run(sessions, job.id)
        claimed_job = await _get(sessions, Job, job.id)
        ctx = JobContext(
            job=claimed_job,
            kind=get_kind("page.read"),
            worker_id=WORKER,
            session_factory=sessions,
        )

        await read_pages(ctx, PageReadPayload(capture_id=capture.id))

        assert reader.calls == [0, 1, 2]
        assert await _count(sessions, Story) == 1

    async def test_empty_and_unclear_pages_are_stored_as_read(
        self, sessions: Sessions, reader: FakeReader
    ) -> None:
        _, _, capture, _, job = await _scene(sessions, pages=2)
        reader.texts = ["", "[unclear]"]

        await _claim_and_run(sessions, job.id)

        texts = sorted(await _all(sessions, DerivedText), key=lambda t: t.text)
        assert [(t.text, t.language) for t in texts] == [
            ("", "en"),
            ("[unclear]", "en"),
        ]
        current = await _get(sessions, Capture, capture.id)
        assert current.status == STATUS_READY
        story = await _get(sessions, Story, current.story_id)
        assert story.content == "[unclear]"


class TestAvailability:
    async def test_reading_off_waits_then_resumes_through_the_sweeper(
        self,
        sessions: Sessions,
        reader: FakeReader,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        author, _, capture, media, job = await _scene(sessions)
        monkeypatch.setattr(get_settings(), "page_reading_enabled", False)

        await _claim_and_run(sessions, job.id)

        waiting = await _get(sessions, Job, job.id)
        assert waiting.status == JOB_WAITING
        assert waiting.wait_reason == WAIT_NO_PROVIDER
        assert waiting.attempts == 0
        assert (await _get(sessions, Capture, capture.id)).status == STATUS_WAITING
        assert reader.calls == []

        # Still off: the sweeper leaves it waiting.
        assert (await sweep_once(sessions)).waiting_requeued == 0

        monkeypatch.setattr(get_settings(), "page_reading_enabled", True)
        assert (await sweep_once(sessions)).waiting_requeued == 1
        assert (await _get(sessions, Job, job.id)).status == STATUS_QUEUED
        await _due_now(sessions, job.id)
        await _claim_and_run(sessions, job.id)

        assert reader.calls == [0, 1, 2]
        await _assert_drafted(sessions, capture, media, author)

    async def test_provider_check(
        self, reader: FakeReader, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        check = get_provider_check("llm_images")
        assert await check() is True

        reader.supports_images = False
        assert await check() is False

        reader.supports_images = True
        monkeypatch.setattr(get_settings(), "page_reading_enabled", False)
        assert await check() is False

    async def test_provider_that_cannot_be_built_is_unavailable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def broken() -> Any:
            raise AIProviderError("misconfigured", code="invalid_request")

        registry = SimpleNamespace(get_llm_provider=lambda region=None: broken())
        monkeypatch.setattr(page_read, "get_provider_registry", lambda: registry)

        assert await get_provider_check("llm_images")() is False


class TestFailures:
    async def test_non_retryable_provider_error_fails_the_capture(
        self, sessions: Sessions, reader: FakeReader
    ) -> None:
        _, _, capture, _, job = await _scene(sessions)
        reader.fail_on[1] = AIProviderError(
            SECRET, retryable=False, code="invalid_request", provider="fake"
        )

        await _claim_and_run(sessions, job.id)

        failed = await _get(sessions, Job, job.id)
        assert failed.status == JOB_FAILED
        assert failed.last_error is not None
        assert SECRET not in failed.last_error
        assert (await _get(sessions, Capture, capture.id)).status == STATUS_FAILED
        assert await _count(sessions, Story) == 0
        # Page 1 was read and is kept for a later retry.
        assert await _count(sessions, DerivedText) == 1

    async def test_retryable_provider_error_queues_the_job_again(
        self, sessions: Sessions, reader: FakeReader
    ) -> None:
        _, _, capture, _, job = await _scene(sessions)
        reader.fail_on[1] = AIProviderError(
            SECRET, retryable=True, code="rate_limit", provider="fake"
        )

        await _claim_and_run(sessions, job.id)

        queued = await _get(sessions, Job, job.id)
        assert queued.status == STATUS_QUEUED
        assert queued.last_error is not None
        assert queued.last_error.startswith("ai_provider.rate_limit")
        assert (await _get(sessions, Capture, capture.id)).status == STATUS_WORKING

    async def test_missing_page_image_fails_the_capture(
        self, sessions: Sessions, reader: FakeReader
    ) -> None:
        _, _, capture, media, job = await _scene(sessions)
        (Path(get_settings().local_media_path) / media[1].storage_path).unlink()

        await _claim_and_run(sessions, job.id)

        failed = await _get(sessions, Job, job.id)
        assert failed.status == JOB_FAILED
        assert failed.last_error == "permanent: page_missing"
        assert (await _get(sessions, Capture, capture.id)).status == STATUS_FAILED
        assert reader.calls == [0]

    async def test_lease_taken_before_the_draft_commits_writes_no_draft(
        self,
        sessions: Sessions,
        reader: FakeReader,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _, _, capture, _, job = await _scene(sessions)

        async def steal_then_tidy(texts: list[str]) -> TidyResult:
            # The sweeper re-queued the job and another worker claimed it.
            async with sessions() as db:
                await db.execute(
                    update(Job).where(Job.id == job.id).values(locked_by=OTHER)
                )
                await db.commit()
            return await page_tidy(texts)

        monkeypatch.setattr(page_read, "page_tidy", steal_then_tidy)

        await _claim_and_run(sessions, job.id)

        assert await _count(sessions, Story) == 0
        assert await _count(sessions, StoryAttachment) == 0
        current = await _get(sessions, Capture, capture.id)
        assert current.status == STATUS_WORKING
        assert current.story_id is None
        # No outcome was written over the new owner.
        stolen = await _get(sessions, Job, job.id)
        assert (stolen.status, stolen.locked_by) == (STATUS_RUNNING, OTHER)

    async def test_too_long_a_body_fails_the_capture(
        self, sessions: Sessions, reader: FakeReader
    ) -> None:
        _, _, capture, _, job = await _scene(sessions)
        reader.texts = ["word " * 4000] * 3  # 60,000 characters in all

        await _claim_and_run(sessions, job.id)

        failed = await _get(sessions, Job, job.id)
        assert failed.status == JOB_FAILED
        assert failed.last_error == "permanent: draft_too_long"
        assert (await _get(sessions, Capture, capture.id)).status == STATUS_FAILED
        assert await _count(sessions, Story) == 0
        # The pages' text is kept for "write it myself" or a retry.
        assert await _count(sessions, DerivedText) == 3

    async def test_superseded_job_reads_nothing(
        self, sessions: Sessions, reader: FakeReader
    ) -> None:
        _, _, capture, _, job = await _scene(sessions)
        async with sessions() as db:
            await db.execute(
                update(Capture).where(Capture.id == capture.id).values(job_id=uuid4())
            )
            await db.commit()

        await _claim_and_run(sessions, job.id)

        assert reader.calls == []
        assert (await _get(sessions, Job, job.id)).status == STATUS_SUCCEEDED
        assert (await _get(sessions, Capture, capture.id)).status == STATUS_PENDING


class TestWithdrawal:
    """A job finishing after withdrawal recreates no source, text or story (D9)."""

    @staticmethod
    def _during_page(
        reader: FakeReader, page: int, withdraw: Callable[[], Awaitable[None]]
    ) -> None:
        """Run *withdraw* while *page* is being read (after the call starts)."""
        read = reader.generate

        async def generate(*args: Any, **kwargs: Any) -> GenerateResult:
            if len(reader.calls) == page:
                await withdraw()
            return await read(*args, **kwargs)

        reader.generate = generate  # type: ignore[method-assign]

    async def test_capture_deleted_while_reading_writes_nothing_more(
        self, sessions: Sessions, reader: FakeReader
    ) -> None:
        _, _, capture, media, job = await _scene(sessions)

        async def withdraw() -> None:
            async with sessions() as db:
                await delete_captures(db, Capture.id == capture.id)
                await db.commit()

        self._during_page(reader, 1, withdraw)

        await _claim_and_run(sessions, job.id)

        assert (await _get(sessions, Job, job.id)).status == STATUS_SUCCEEDED
        assert await _count(sessions, Capture) == 0
        assert await _count(sessions, Story) == 0
        assert await _count(sessions, StoryAttachment) == 0
        # Only the page read before the withdrawal keeps its text, with its
        # owner; the pages themselves stay and nothing new is made.
        texts = await _all(sessions, DerivedText)
        assert [t.media_id for t in texts] == [media[0].id]
        assert await _count(sessions, Media) == len(media)

    async def test_page_deleted_while_reading_is_not_recreated(
        self, sessions: Sessions, reader: FakeReader
    ) -> None:
        author, _, capture, media, job = await _scene(sessions)
        withdrawn = media[1]

        async def withdraw() -> None:
            async with sessions() as db:
                await delete_media(db, author.id, withdrawn.id)

        self._during_page(reader, 1, withdraw)

        await _claim_and_run(sessions, job.id)

        assert (await _get(sessions, Job, job.id)).status == STATUS_SUCCEEDED
        async with sessions() as db:
            assert await db.get(Media, withdrawn.id) is None
            assert (
                await db.execute(
                    select(DerivedText).where(DerivedText.media_id == withdrawn.id)
                )
            ).first() is None
            assert (
                await db.execute(
                    select(StoryAttachment).where(
                        StoryAttachment.media_id == withdrawn.id
                    )
                )
            ).first() is None
        # The draft holds only the pages still there, and none of the
        # withdrawn page's text.
        (story,) = await _all(sessions, Story)
        assert PAGES[1].split("\n")[0] not in story.content
        assert story.from_capture is True
        sources = sorted(
            await _all(sessions, StoryAttachment), key=lambda a: a.position
        )
        assert [a.media_id for a in sources] == [media[0].id, media[2].id]
        assert (await _get(sessions, Capture, capture.id)).story_id == story.id

    async def test_every_page_withdrawn_before_the_draft_removes_the_capture(
        self,
        sessions: Sessions,
        reader: FakeReader,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        author, _, capture, media, job = await _scene(sessions)

        async def withdraw_all_then_tidy(texts: list[str]) -> TidyResult:
            async with sessions() as db:
                for item in media:
                    await delete_media(db, author.id, item.id)
            return await page_tidy(texts)

        monkeypatch.setattr(page_read, "page_tidy", withdraw_all_then_tidy)

        await _claim_and_run(sessions, job.id)

        # Nothing is left to read or write, so no capture is left "working".
        assert (await _get(sessions, Job, job.id)).status == STATUS_SUCCEEDED
        assert await _count(sessions, Capture) == 0
        assert await _count(sessions, Story) == 0

    async def test_one_page_withdrawn_while_tidying_fails_the_capture(
        self,
        sessions: Sessions,
        reader: FakeReader,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        author, _, capture, media, job = await _scene(sessions)

        async def withdraw_one_then_tidy(texts: list[str]) -> TidyResult:
            async with sessions() as db:
                await delete_media(db, author.id, media[1].id)
            return await page_tidy(texts)

        monkeypatch.setattr(page_read, "page_tidy", withdraw_one_then_tidy)

        await _claim_and_run(sessions, job.id)

        # The member can try again or write it themselves.
        assert (await _get(sessions, Job, job.id)).status == JOB_FAILED
        assert (await _get(sessions, Capture, capture.id)).status == STATUS_FAILED
        assert await _count(sessions, Story) == 0

    async def test_capture_deleted_before_the_draft_commits_makes_no_story(
        self,
        sessions: Sessions,
        reader: FakeReader,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _, _, capture, media, job = await _scene(sessions)

        async def withdraw_then_tidy(texts: list[str]) -> TidyResult:
            async with sessions() as db:
                await delete_captures(db, Capture.id == capture.id)
                await db.commit()
            return await page_tidy(texts)

        monkeypatch.setattr(page_read, "page_tidy", withdraw_then_tidy)

        await _claim_and_run(sessions, job.id)

        assert (await _get(sessions, Job, job.id)).status == STATUS_SUCCEEDED
        assert await _count(sessions, Story) == 0
        assert await _count(sessions, StoryAttachment) == 0
        assert await _count(sessions, Media) == len(media)
        async with sessions() as db:
            marked = (
                await db.execute(select(Media).where(Media.from_capture.is_(True)))
            ).all()
        assert marked == []

    async def test_a_deleted_draft_is_not_made_again_by_a_late_job(
        self, sessions: Sessions, reader: FakeReader, story_tripwire: WorldTripwire
    ) -> None:
        _, _, capture, _, job = await _scene(sessions)
        await _claim_and_run(sessions, job.id)
        story = (await _all(sessions, Story))[0]
        # The member deletes the draft (seeded: the story's own delete path is
        # tested elsewhere). The capture keeps no draft.
        with story_tripwire.paused():
            async with sessions() as db:
                row = await db.get(Story, story.id)
                assert row is not None
                await db.execute(
                    update(Capture)
                    .where(Capture.id == capture.id)
                    .values(story_id=None)
                )
                await db.delete(row)
                await db.commit()

        # A late or repeated run of the same job finds the capture ready.
        claimed_job = await _get(sessions, Job, job.id)
        ctx = JobContext(
            job=claimed_job,
            kind=get_kind("page.read"),
            worker_id=WORKER,
            session_factory=sessions,
        )
        await read_pages(ctx, PageReadPayload(capture_id=capture.id))

        assert await _count(sessions, Story) == 0
        assert reader.calls == [0, 1, 2]


class TestSplitLanguage:
    @pytest.mark.parametrize(
        ("output", "expected"),
        [
            ("en\nDear Ruth,\nhello", ("en", "Dear Ruth,\nhello")),
            ("pt-BR\n\n[unclear]\n", ("pt-BR", "[unclear]")),
            ("und", ("und", "")),
            ("", (None, "")),
            # No tag: the text is kept whole.
            ("Dear Ruth,\nhello", (None, "Dear Ruth,\nhello")),
        ],
    )
    async def test_split(self, output: str, expected: tuple[str | None, str]) -> None:
        assert split_language(output) == expected


async def test_recording_survives_worker_loss_after_transcription(
    sessions: Sessions,
) -> None:
    """The second worker can finish after the first lease expires, without rebilling."""
    from app.adapters.transcription import Transcript, Segment
    from app.services.capture import recording

    _, _, capture, media, job = await _scene(sessions, pages=1)
    async with sessions() as db:
        await db.execute(
            update(Capture)
            .where(Capture.id == capture.id)
            .values(kind="recording", transcript_status="pending")
        )
        await db.execute(
            update(Media)
            .where(Media.id == media[0].id)
            .values(content_type="audio/mpeg", duration_ms=10000, from_capture=True)
        )
        await db.execute(
            update(Job).where(Job.id == job.id).values(kind="audio.transcribe")
        )
        await db.commit()
    claimed = await claim_next(WORKER, session_factory=sessions)
    assert claimed and claimed.id == job.id
    assert await claim_next("worker-2", session_factory=sessions) is None
    ctx = JobContext(
        job=claimed,
        kind=get_kind("audio.transcribe"),
        worker_id=WORKER,
        session_factory=sessions,
    )
    provider = AsyncMock()
    provider.transcribe.return_value = Transcript(
        "whisper", "tiny", "en", [Segment(start_ms=0, end_ms=5000, text="Home.")], 10
    )
    with (
        patch.object(recording, "get_provider", return_value=provider),
        patch.object(recording, "get_provider_registry", side_effect=ValueError),
    ):
        with patch.object(recording, "make_draft", side_effect=Killed):
            with pytest.raises(Killed):
                await recording.transcribe(ctx, PageReadPayload(capture_id=capture.id))
        assert await _count(sessions, DerivedText) == 1
        async with sessions() as db:
            await db.execute(
                update(Job)
                .where(Job.id == job.id)
                .values(locked_at=datetime.now(UTC) - timedelta(minutes=21))
            )
            await db.commit()
        assert (await sweep_once(sessions)).lease_requeued == 1
        await _due_now(sessions, job.id)
        await _claim_and_run(sessions, job.id)
        provider.transcribe.assert_awaited_once()
    assert await _count(sessions, AIUsageEvent) == 1
    assert await _count(sessions, DerivedText) == 1
    assert await _count(sessions, Story) == 1
    assert (await _get(sessions, Capture, capture.id)).status == STATUS_READY
