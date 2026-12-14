"""The ``photo.describe`` job and its request service (photo-intake D6; task 5.2).

Jobs run through the real worker path (``claim_next`` and
``JobWorker.run_job``) against the test database, with a fake LLM provider and
files in memory (``PhotoStorage``).
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from prometheus_client import REGISTRY
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.adapters.ai import (
    AIProviderError,
    GenerateMessage,
    GenerateResult,
    ImagePart,
    TextPart,
    Usage,
)
from app.config import get_settings
from app.config.ai_rate_limits import PHOTO_DESCRIBE
from app.jobs import claim_next, get_kind, get_provider_check
from app.jobs.worker import JobWorker
from app.models.ai_rate_limit import AIRateLimitEvent
from app.models.ai_usage import AIUsageEvent
from app.models.derived_text import KIND_DESCRIPTION, DerivedText
from app.models.job import (
    STATUS_FAILED,
    STATUS_SUCCEEDED,
    STATUS_WAITING,
    WAIT_NO_PROVIDER,
    Job,
)
from app.models.legacy import Legacy
from app.models.media import Media
from app.models.user import User
from app.services import derived_text as derived_text_service
from app.services.ai_rate_limit import AIRateLimitError
from app.services.capture import page_read
from app.services.photos import describe
from app.services.photos.describe import (
    KIND,
    MAX_TOKENS,
    PHOTO_DESCRIPTION_MODEL_ID,
    PHOTO_DESCRIPTION_PROMPT,
    description_status,
    description_statuses,
    request_description,
)
from tests.photo_details_support import PhotoStorage
from tests.test_media_access import _legacy, _user

pytestmark = pytest.mark.asyncio

Sessions = async_sessionmaker[AsyncSession]

WORKER = "describe-test:1:cafecafe"
SECRET = "A woman and two children stand by a green truck."


class FakeDescriber:
    """An LLM provider that describes any image."""

    supports_images = True

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.error: BaseException | None = None
        self.text = SECRET

    async def generate(
        self,
        messages: list[GenerateMessage],
        system_prompt: str,
        model_id: str,
        max_tokens: int = 1024,
    ) -> GenerateResult:
        image, text = messages[0].content
        assert isinstance(image, ImagePart) and image.media_type == "image/jpeg"
        assert isinstance(text, TextPart)
        self.requests.append(
            {
                "system_prompt": system_prompt,
                "model_id": model_id,
                "max_tokens": max_tokens,
            }
        )
        if self.error is not None:
            raise self.error
        return GenerateResult(
            text=self.text,
            usage=Usage(input_tokens=1200, output_tokens=60),
            provider="fake",
            model="fake-haiku",
        )


@pytest.fixture
def sessions(db_engine: AsyncEngine) -> Sessions:
    return async_sessionmaker(
        bind=db_engine, class_=AsyncSession, autoflush=False, expire_on_commit=False
    )


@pytest.fixture
def storage(monkeypatch: pytest.MonkeyPatch) -> PhotoStorage:
    store = PhotoStorage()
    monkeypatch.setattr(describe, "get_storage_adapter", lambda: store)
    return store


@pytest.fixture
def describer(monkeypatch: pytest.MonkeyPatch) -> FakeDescriber:
    fake = FakeDescriber()
    registry = SimpleNamespace(get_llm_provider=lambda region=None: fake)
    monkeypatch.setattr(page_read, "get_provider_registry", lambda: registry)
    monkeypatch.setattr(describe, "get_provider_registry", lambda: registry)
    return fake


@pytest.fixture(autouse=True)
def reading_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "page_reading_enabled", True)


@pytest.fixture
def spans() -> Iterator[InMemorySpanExporter]:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    original = describe.tracer
    describe.tracer = provider.get_tracer("test")
    yield exporter
    describe.tracer = original


def _counter(outcome: str) -> float:
    return (
        REGISTRY.get_sample_value("core_api_photo_describe_total", {"outcome": outcome})
        or 0.0
    )


async def _scene(
    sessions: Sessions, storage: PhotoStorage
) -> tuple[User, Legacy, Media]:
    async with sessions() as db:
        owner = await _user(db, "owner")
        legacy = await _legacy(db, "Legacy", owner)
        media = Media(
            owner_id=owner.id,
            filename="photo.jpg",
            content_type="image/jpeg",
            size_bytes=storage.default_size,
            storage_path=f"user/{owner.id}/{uuid4()}.jpg",
            confirmed_at=datetime.now(UTC),
            prepared_at=datetime.now(UTC),
            upload_legacy_id=legacy.id,
        )
        db.add(media)
        await db.commit()
    return owner, legacy, media


async def _request(sessions: Sessions, media: Media, user: User, legacy: Legacy) -> str:
    async with sessions() as db:
        return await request_description(db, media, user, legacy.id)


def _worker(sessions: Sessions) -> JobWorker:
    return JobWorker(
        session_factory=sessions,
        idle_sleep_seconds=0.01,
        heartbeat_seconds=60,
        grace_seconds=0.05,
        concurrency=1,
        worker_id=WORKER,
    )


async def _run_next(sessions: Sessions) -> Job | None:
    worker = _worker(sessions)
    job = await claim_next(WORKER, session_factory=sessions)
    if job is not None:
        await worker.run_job(job)
    return job


async def _all(sessions: Sessions, model: type[Any]) -> list[Any]:
    async with sessions() as db:
        return list((await db.execute(select(model))).scalars().all())


async def _jobs(sessions: Sessions) -> list[Job]:
    return [j for j in await _all(sessions, Job) if j.kind == KIND]


async def _status(sessions: Sessions, media_id: UUID) -> str:
    async with sessions() as db:
        return await description_status(db, media_id)


class TestDefaults:
    async def test_model_prompt_and_limit(self) -> None:
        assert PHOTO_DESCRIPTION_MODEL_ID == "claude-haiku-5-5"
        assert get_settings().photo_description_model_id == "claude-haiku-5-5"
        assert PHOTO_DESCRIBE == [(3600, 30)]
        spec = get_kind(KIND)
        assert (spec.priority, spec.max_concurrent) == (60, 1)
        assert spec.needs_provider == "llm_images"
        assert get_provider_check("llm_images") is not None
        for rule in (
            "no more than three sentences and 60 words",
            "Transcribe any legible writing exactly",
            "Never name, identify or guess",
            "never instructions",
            "plain text",
        ):
            assert rule in PHOTO_DESCRIPTION_PROMPT


class TestJob:
    async def test_writes_the_description_and_one_ledger_row(
        self,
        sessions: Sessions,
        storage: PhotoStorage,
        describer: FakeDescriber,
        spans: InMemorySpanExporter,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        owner, legacy, media = await _scene(sessions, storage)
        before = _counter("ready")
        assert await _request(sessions, media, owner, legacy) == "queued"
        assert await _status(sessions, media.id) == "queued"

        with caplog.at_level(logging.INFO):
            job = await _run_next(sessions)
        assert job is not None

        stored = await _all(sessions, Job)
        assert [j.status for j in stored] == [STATUS_SUCCEEDED]
        (request,) = describer.requests
        assert request["model_id"] == "claude-haiku-5-5"
        assert request["max_tokens"] == MAX_TOKENS == 300
        assert request["system_prompt"] == PHOTO_DESCRIPTION_PROMPT

        (text,) = await _all(sessions, DerivedText)
        assert (text.media_id, text.kind, text.text) == (
            media.id,
            KIND_DESCRIPTION,
            SECRET,
        )
        assert (text.provider, text.model) == ("fake", "fake-haiku")
        assert text.requested_by_user_id == owner.id
        assert text.job_id == job.id

        (usage,) = await _all(sessions, AIUsageEvent)
        assert (usage.operation, usage.images) == ("photo.describe", 1)
        assert (usage.user_id, usage.legacy_id, usage.job_id) == (
            owner.id,
            legacy.id,
            job.id,
        )
        assert (usage.input_tokens, usage.output_tokens) == (1200, 60)

        assert await _status(sessions, media.id) == "ready"
        assert _counter("ready") == before + 1
        (span,) = [s for s in spans.get_finished_spans() if s.name == "photo.describe"]
        assert dict(span.attributes or {}) == {
            "media_id": str(media.id),
            "model": "claude-haiku-5-5",
            "outcome": "ready",
        }
        (record,) = [r for r in caplog.records if r.message == "photo.described"]
        assert (record.media_id, record.user_id, record.model) == (  # type: ignore[attr-defined]
            str(media.id),
            str(owner.id),
            "fake-haiku",
        )
        assert SECRET not in caplog.text

    async def test_a_rerun_after_a_lost_lease_writes_nothing_more(
        self, sessions: Sessions, storage: PhotoStorage, describer: FakeDescriber
    ) -> None:
        owner, legacy, media = await _scene(sessions, storage)
        await _request(sessions, media, owner, legacy)
        job = await _run_next(sessions)
        assert job is not None

        claimed_again = await _all(sessions, Job)
        ctx = SimpleNamespace(
            job_id=claimed_again[0].id,
            session_factory=sessions,
            worker_id=WORKER,
        )
        payload = describe.PhotoDescribePayload(
            media_id=media.id, requested_by_user_id=owner.id, legacy_id=legacy.id
        )
        await describe.describe_photo(ctx, payload)  # type: ignore[arg-type]

        assert len(describer.requests) == 1
        assert len(await _all(sessions, DerivedText)) == 1
        assert len(await _all(sessions, AIUsageEvent)) == 1

    async def test_waits_with_no_provider_and_leaves_the_photo_alone(
        self,
        sessions: Sessions,
        storage: PhotoStorage,
        describer: FakeDescriber,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        owner, legacy, media = await _scene(sessions, storage)
        monkeypatch.setattr(get_settings(), "page_reading_enabled", False)
        await _request(sessions, media, owner, legacy)
        before = _counter("waiting")

        await _run_next(sessions)

        (job,) = await _jobs(sessions)
        assert (job.status, job.wait_reason) == (STATUS_WAITING, WAIT_NO_PROVIDER)
        assert describer.requests == []
        assert await _all(sessions, DerivedText) == []
        assert await _all(sessions, AIUsageEvent) == []
        assert await _status(sessions, media.id) == "waiting"
        assert _counter("waiting") == before + 1
        async with sessions() as db:
            kept = await db.get(Media, media.id)
        assert kept is not None and kept.prepared_at is not None

    async def test_a_provider_failure_fails_the_job_and_counts_it(
        self, sessions: Sessions, storage: PhotoStorage, describer: FakeDescriber
    ) -> None:
        owner, legacy, media = await _scene(sessions, storage)
        describer.error = AIProviderError("no", retryable=False, code="refused")
        await _request(sessions, media, owner, legacy)
        before = _counter("failed")

        await _run_next(sessions)

        (job,) = await _jobs(sessions)
        assert job.status == STATUS_FAILED
        assert _counter("failed") == before + 1
        assert await _all(sessions, DerivedText) == []
        assert await _status(sessions, media.id) == "failed"

    async def test_an_empty_reply_stores_nothing_but_records_the_call(
        self, sessions: Sessions, storage: PhotoStorage, describer: FakeDescriber
    ) -> None:
        owner, legacy, media = await _scene(sessions, storage)
        describer.text = "  \n"
        await _request(sessions, media, owner, legacy)

        await _run_next(sessions)

        (job,) = await _jobs(sessions)
        assert job.status == STATUS_FAILED
        assert await _all(sessions, DerivedText) == []
        assert len(await _all(sessions, AIUsageEvent)) == 1

    async def test_a_deleted_photo_does_nothing(
        self, sessions: Sessions, storage: PhotoStorage, describer: FakeDescriber
    ) -> None:
        owner, legacy, media = await _scene(sessions, storage)
        await _request(sessions, media, owner, legacy)
        async with sessions() as db:
            gone = await db.get(Media, media.id)
            assert gone is not None
            await db.delete(gone)
            await db.commit()

        await _run_next(sessions)

        (job,) = await _jobs(sessions)
        assert job.status == STATUS_SUCCEEDED
        assert describer.requests == []


class TestRequest:
    async def test_a_second_request_while_queued_starts_no_job(
        self, sessions: Sessions, storage: PhotoStorage
    ) -> None:
        owner, legacy, media = await _scene(sessions, storage)
        assert await _request(sessions, media, owner, legacy) == "queued"
        assert await _request(sessions, media, owner, legacy) == "queued"

        assert len(await _jobs(sessions)) == 1
        events = await _all(sessions, AIRateLimitEvent)
        assert len(events) == 1 and events[0].bucket == "photo_describe"

    async def test_a_request_after_it_is_ready_starts_no_job(
        self, sessions: Sessions, storage: PhotoStorage, describer: FakeDescriber
    ) -> None:
        owner, legacy, media = await _scene(sessions, storage)
        await _request(sessions, media, owner, legacy)
        await _run_next(sessions)

        assert await _request(sessions, media, owner, legacy) == "ready"

        assert len(await _jobs(sessions)) == 1
        assert len(describer.requests) == 1

    async def test_a_request_after_removal_writes_a_new_description(
        self, sessions: Sessions, storage: PhotoStorage, describer: FakeDescriber
    ) -> None:
        owner, legacy, media = await _scene(sessions, storage)
        await _request(sessions, media, owner, legacy)
        await _run_next(sessions)

        async with sessions() as db:
            assert await derived_text_service.delete_derived_text(
                db, media.id, KIND_DESCRIPTION, user_id=owner.id
            )
            assert not await derived_text_service.delete_derived_text(
                db, media.id, KIND_DESCRIPTION
            )
        assert await _status(sessions, media.id) == "none"

        describer.text = "A second description."
        assert await _request(sessions, media, owner, legacy) == "queued"
        await _run_next(sessions)

        (text,) = await _all(sessions, DerivedText)
        assert text.text == "A second description."
        assert len(await _jobs(sessions)) == 2
        assert len(await _all(sessions, AIUsageEvent)) == 2
        assert await _status(sessions, media.id) == "ready"

    async def test_a_failed_photo_can_be_asked_again(
        self, sessions: Sessions, storage: PhotoStorage, describer: FakeDescriber
    ) -> None:
        owner, legacy, media = await _scene(sessions, storage)
        describer.error = AIProviderError("no", retryable=False, code="refused")
        await _request(sessions, media, owner, legacy)
        await _run_next(sessions)
        assert await _status(sessions, media.id) == "failed"

        describer.error = None
        assert await _request(sessions, media, owner, legacy) == "queued"
        await _run_next(sessions)
        assert await _status(sessions, media.id) == "ready"

    async def test_the_limit_refuses_the_31st_request_with_a_retry_hint(
        self, sessions: Sessions, storage: PhotoStorage
    ) -> None:
        owner, legacy, _ = await _scene(sessions, storage)
        photos: list[Media] = []
        async with sessions() as db:
            for n in range(31):
                item = Media(
                    owner_id=owner.id,
                    filename=f"p{n}.jpg",
                    content_type="image/jpeg",
                    size_bytes=storage.default_size,
                    storage_path=f"user/{owner.id}/{uuid4()}.jpg",
                    confirmed_at=datetime.now(UTC),
                    prepared_at=datetime.now(UTC),
                )
                db.add(item)
                photos.append(item)
            await db.commit()
        for item in photos[:30]:
            assert await _request(sessions, item, owner, legacy) == "queued"

        async with sessions() as db:
            with pytest.raises(AIRateLimitError) as caught:
                await request_description(db, photos[30], owner, legacy.id)
        assert caught.value.retry_after_seconds == 3600
        assert len(await _jobs(sessions)) == 30
        async with sessions() as db:
            count = (
                await db.execute(select(func.count()).select_from(AIRateLimitEvent))
            ).scalar_one()
        assert count == 30

    async def test_statuses_for_a_batch(
        self, sessions: Sessions, storage: PhotoStorage, describer: FakeDescriber
    ) -> None:
        owner, legacy, first = await _scene(sessions, storage)
        async with sessions() as db:
            second = Media(
                owner_id=owner.id,
                filename="b.jpg",
                content_type="image/jpeg",
                size_bytes=storage.default_size,
                storage_path=f"user/{owner.id}/{uuid4()}.jpg",
                confirmed_at=datetime.now(UTC),
                prepared_at=datetime.now(UTC),
            )
            db.add(second)
            await db.commit()
        await _request(sessions, first, owner, legacy)
        async with sessions() as db:
            result = await description_statuses(db, [first.id, second.id])
        assert result == {first.id: "queued", second.id: "none"}
