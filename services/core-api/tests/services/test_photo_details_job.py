"""The ``photo.details`` job and the hold-back (photo-intake D2-D5; task 3.1).

Jobs run through the real worker path (``claim_next`` and
``JobWorker.run_job``) against the test database, with files in memory
(``PhotoStorage``). The media tripwire is armed, so every commit the confirm
step and the job make must note its World change.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from prometheus_client import REGISTRY
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.jobs import get_kind
from app.models.associations import MediaLegacy
from app.models.job import (
    STATUS_FAILED,
    STATUS_QUEUED,
    STATUS_SUCCEEDED,
    Job,
)
from app.models.legacy import Legacy
from app.models.media import Media
from app.models.user import User
from app.models.world import WorldChange
from app.services import media as media_service
from app.services.capture_rules import mark_capture_sources
from app.services.photos import details_job
from app.services.photos.errors import UnhandledLayoutError
from app.services.photos.metadata import read_details
from app.services.photos.queue import (
    PHOTO_DETAILS_KIND,
    photo_details_dedupe_key,
    queue_photo_details,
)
from tests.conftest import create_auth_headers_for_user
from tests.photo_details_support import (
    PhotoStorage,
    job_sessions,
    run_photo_details,
    use_photo_storage,
)
from tests.services.photo_fixtures import (
    DAYTON,
    GPS_MARKER,
    iphone_jpeg,
    plain_jpeg,
    png_with_exif,
)
from tests.test_media_access import _legacy, _member, _user
from tests.world_tripwire import WorldTripwire

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("media_tripwire"),
]

T0 = datetime(2020, 1, 1, tzinfo=UTC)
DAYTON_PLACE = "near Dayton, Ohio, United States"


@dataclass
class Scene:
    legacy: Legacy
    owner: User  # advocate; uploads the photo
    other: User  # advocate; another member of the gallery's legacy
    media: Media
    path: str


@pytest.fixture
def storage(monkeypatch: pytest.MonkeyPatch) -> PhotoStorage:
    return use_photo_storage(monkeypatch)


async def _scene(
    db: AsyncSession,
    wire: WorldTripwire,
    storage: PhotoStorage,
    data: bytes,
    *,
    from_capture: bool = False,
    confirmed: bool = False,
    prepared: bool = False,
) -> Scene:
    """An owner's upload of ``data`` into a legacy's gallery, not yet confirmed
    unless asked."""
    with wire.paused():
        creator = await _user(db, "creator")
        legacy = await _legacy(db, "Photo Legacy", creator)
        owner = await _user(db, "owner")
        other = await _user(db, "other")
        await _member(db, legacy, owner, "advocate")
        await _member(db, legacy, other, "advocate")
        path = f"users/{owner.id}/{uuid4()}.jpg"
        storage.put(path, data)
        now = datetime.now(UTC)
        media = Media(
            owner_id=owner.id,
            filename="IMG_0001.jpg",
            content_type="image/jpeg",
            size_bytes=len(data),
            storage_path=path,
            upload_legacy_id=legacy.id,
            from_capture=from_capture,
            confirmed_at=now if confirmed else None,
            prepared_at=now if prepared else None,
        )
        db.add(media)
        await db.flush()
        db.add(
            MediaLegacy(
                media_id=media.id, legacy_id=legacy.id, role="primary", position=0
            )
        )
        await db.commit()
    return Scene(legacy=legacy, owner=owner, other=other, media=media, path=path)


async def _confirmed(
    db: AsyncSession, wire: WorldTripwire, storage: PhotoStorage, data: bytes, **kw: Any
) -> Scene:
    scene = await _scene(db, wire, storage, data, **kw)
    await media_service.confirm_upload(db, scene.owner.id, scene.media.id)
    return scene


async def _row(engine: AsyncEngine, media_id: UUID) -> Media:
    async with job_sessions(engine)() as db:
        media = await db.get(Media, media_id)
        assert media is not None
        return media


async def _job(engine: AsyncEngine, media_id: UUID) -> Job:
    async with job_sessions(engine)() as db:
        job = (
            await db.execute(
                select(Job).where(Job.dedupe_key == photo_details_dedupe_key(media_id))
            )
        ).scalar_one()
        return job


async def _due_now(engine: AsyncEngine, job_id: UUID, **values: Any) -> None:
    async with job_sessions(engine)() as db:
        await db.execute(
            update(Job).where(Job.id == job_id).values(run_after=T0, **values)
        )
        await db.commit()


async def _created_notes(db: AsyncSession, scene: Scene) -> list[str]:
    rows = await db.execute(
        select(WorldChange.kind).where(
            WorldChange.legacy_id == scene.legacy.id,
            WorldChange.ref_type == "media",
            WorldChange.ref_id == scene.media.id,
        )
    )
    return list(rows.scalars().all())


def _h(user: User) -> dict[str, str]:
    return create_auth_headers_for_user(user)


async def _sees(client: AsyncClient, user: User, scene: Scene) -> dict[str, bool]:
    """Whether ``user`` finds the photo on each surface."""
    media_id = str(scene.media.id)
    base = f"/api/world/v1/legacies/{scene.legacy.id}"
    detail = await client.get(f"/api/media/{media_id}", headers=_h(user))
    content = await client.get(
        f"{base}/media/{media_id}/content", headers=_h(user), follow_redirects=False
    )
    listing = await client.get(
        "/api/media/", params={"legacy_id": str(scene.legacy.id)}, headers=_h(user)
    )
    world = await client.get(f"{base}/world", headers=_h(user))
    assert detail.status_code in (200, 404), detail.text
    assert content.status_code in (307, 404), content.text
    assert listing.status_code == 200 and world.status_code == 200
    return {
        "detail": detail.status_code == 200,
        "content": content.status_code == 307,
        "list": media_id in {m["id"] for m in listing.json()},
        "snapshot": media_id in {m["id"] for m in world.json()["media"]},
    }


async def _cursor(client: AsyncClient, user: User, scene: Scene) -> str:
    world = await client.get(
        f"/api/world/v1/legacies/{scene.legacy.id}/world", headers=_h(user)
    )
    assert world.status_code == 200
    cursor: str = world.json()["cursor"]
    return cursor


async def _synced(
    client: AsyncClient, user: User, scene: Scene, cursor: str
) -> dict[str, bool]:
    delta = await client.get(
        f"/api/world/v1/legacies/{scene.legacy.id}/world",
        params={"since": cursor},
        headers=_h(user),
    )
    assert delta.status_code == 200, delta.text
    body = delta.json()
    media_id = str(scene.media.id)
    return {
        "changed": media_id in {m["id"] for m in body["media"]},
        "present": media_id in set(body["present"]["media"]),
    }


ALL = {"detail": True, "content": True, "list": True, "snapshot": True}
NONE = {"detail": False, "content": False, "list": False, "snapshot": False}


def _counter(outcome: str) -> float:
    value = REGISTRY.get_sample_value(
        "core_api_photo_details_total", {"outcome": outcome}
    )
    return value or 0.0


class TestRegistration:
    def test_kind_limits(self) -> None:
        kind = get_kind(PHOTO_DETAILS_KIND)
        assert kind.priority == 50
        assert kind.max_concurrent == 1
        assert kind.max_attempts == 5
        assert kind.needs_provider is None
        assert kind.on_failed is details_job.photo_details_on_failed

    async def test_confirm_queues_one_job_for_an_image(
        self,
        db_session: AsyncSession,
        db_engine: AsyncEngine,
        media_tripwire: WorldTripwire,
        storage: PhotoStorage,
    ) -> None:
        scene = await _confirmed(
            db_session, media_tripwire, storage, iphone_jpeg().data
        )
        job = await _job(db_engine, scene.media.id)
        assert job.kind == PHOTO_DETAILS_KIND
        assert job.status == STATUS_QUEUED
        assert job.priority == 50
        assert job.user_id == scene.owner.id
        assert job.payload == {"media_id": str(scene.media.id)}
        assert job.dedupe_key == f"photo.details:{scene.media.id}"
        # Confirming again queues nothing more.
        await media_service.confirm_upload(db_session, scene.owner.id, scene.media.id)
        async with job_sessions(db_engine)() as db:
            jobs = (await db.execute(select(Job))).scalars().all()
        assert [j.id for j in jobs] == [job.id]


class TestHoldBack:
    async def test_other_member_sees_the_photo_only_once_prepared(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        db_engine: AsyncEngine,
        media_tripwire: WorldTripwire,
        storage: PhotoStorage,
    ) -> None:
        scene = await _scene(db_session, media_tripwire, storage, iphone_jpeg().data)
        cursor = await _cursor(client, scene.other, scene)

        await media_service.confirm_upload(db_session, scene.owner.id, scene.media.id)

        # Before preparation: 404 on detail and content, absent from the list
        # and snapshot, and sync carries no change.
        assert await _sees(client, scene.other, scene) == NONE
        assert await _synced(client, scene.other, scene, cursor) == {
            "changed": False,
            "present": False,
        }
        assert await _created_notes(db_session, scene) == []
        # The owner sees it throughout.
        assert await _sees(client, scene.owner, scene) == ALL

        assert len(await run_photo_details(db_engine, refresh=db_session)) == 1

        assert await _sees(client, scene.other, scene) == ALL
        assert await _sees(client, scene.owner, scene) == ALL
        assert await _synced(client, scene.other, scene, cursor) == {
            "changed": True,
            "present": True,
        }
        assert await _created_notes(db_session, scene) == ["media.created"]

    async def test_photo_is_read_cleaned_and_released(
        self,
        db_session: AsyncSession,
        db_engine: AsyncEngine,
        media_tripwire: WorldTripwire,
        storage: PhotoStorage,
    ) -> None:
        original = iphone_jpeg().data
        prepared_before = _counter("prepared")
        scene = await _confirmed(db_session, media_tripwire, storage, original)

        await run_photo_details(db_engine)

        job = await _job(db_engine, scene.media.id)
        assert job.status == STATUS_SUCCEEDED
        row = await _row(db_engine, scene.media.id)
        assert row.prepared_at is not None
        assert row.details_read_at is not None
        assert row.suggested_taken_on == date(2018, 7, 14)
        assert row.suggested_place == DAYTON_PLACE
        # The stored file was replaced by one without GPS, and its size follows.
        assert storage.writes == [scene.path]
        cleaned = storage.files[scene.path]
        assert cleaned != original
        assert GPS_MARKER not in cleaned
        assert read_details(cleaned).had_gps is False
        assert row.size_bytes == len(cleaned)
        assert _counter("prepared") == prepared_before + 1

    async def test_clean_photo_is_released_without_a_write(
        self,
        db_session: AsyncSession,
        db_engine: AsyncEngine,
        media_tripwire: WorldTripwire,
        storage: PhotoStorage,
    ) -> None:
        before = _counter("nothing_to_strip")
        scene = await _confirmed(db_session, media_tripwire, storage, plain_jpeg().data)

        await run_photo_details(db_engine)

        row = await _row(db_engine, scene.media.id)
        assert row.prepared_at is not None
        assert row.suggested_taken_on is None
        assert row.suggested_place is None
        assert storage.writes == []
        assert _counter("nothing_to_strip") == before + 1

    async def test_existing_visible_photo_is_cleaned_in_place(
        self,
        db_session: AsyncSession,
        db_engine: AsyncEngine,
        media_tripwire: WorldTripwire,
        storage: PhotoStorage,
    ) -> None:
        """A photo from before this change stays visible while it is cleaned.
        Dropping a PNG's location chunk changes its size, which readers see, so
        it notes media.updated (a JPEG is cleaned in place at the same size)."""
        original = png_with_exif().data
        scene = await _scene(
            db_session,
            media_tripwire,
            storage,
            original,
            confirmed=True,
            prepared=True,
        )
        prepared_at = (await _row(db_engine, scene.media.id)).prepared_at
        async with job_sessions(db_engine)() as db:
            with media_tripwire.paused():
                await queue_photo_details(db, scene.media)
                await db.commit()

        await run_photo_details(db_engine)

        row = await _row(db_engine, scene.media.id)
        assert row.prepared_at == prepared_at
        assert len(storage.files[scene.path]) < len(original)
        assert row.size_bytes == len(storage.files[scene.path])
        assert row.suggested_taken_on == date(2018, 7, 14)
        assert await _created_notes(db_session, scene) == ["media.updated"]

    async def test_existing_jpeg_cleaned_at_the_same_size_notes_nothing(
        self,
        db_session: AsyncSession,
        db_engine: AsyncEngine,
        media_tripwire: WorldTripwire,
        storage: PhotoStorage,
    ) -> None:
        original = iphone_jpeg().data
        scene = await _scene(
            db_session,
            media_tripwire,
            storage,
            original,
            confirmed=True,
            prepared=True,
        )
        async with job_sessions(db_engine)() as db:
            with media_tripwire.paused():
                await queue_photo_details(db, scene.media)
                await db.commit()

        await run_photo_details(db_engine)

        cleaned = storage.files[scene.path]
        assert cleaned != original and len(cleaned) == len(original)
        assert (await _row(db_engine, scene.media.id)).suggested_place == DAYTON_PLACE
        assert await _created_notes(db_session, scene) == []


class TestCapturedPage:
    async def test_page_is_stripped_and_gets_no_suggestions(
        self,
        db_session: AsyncSession,
        db_engine: AsyncEngine,
        media_tripwire: WorldTripwire,
        storage: PhotoStorage,
    ) -> None:
        scene = await _confirmed(
            db_session,
            media_tripwire,
            storage,
            iphone_jpeg().data,
            from_capture=True,
        )

        await run_photo_details(db_engine)

        row = await _row(db_engine, scene.media.id)
        assert row.prepared_at is not None
        assert row.details_read_at is not None
        assert row.suggested_taken_on is None
        assert row.suggested_place is None
        assert storage.writes == [scene.path]
        assert read_details(storage.files[scene.path]).had_gps is False

    async def test_becoming_a_page_clears_suggestions(
        self,
        db_session: AsyncSession,
        db_engine: AsyncEngine,
        media_tripwire: WorldTripwire,
        storage: PhotoStorage,
    ) -> None:
        scene = await _confirmed(
            db_session, media_tripwire, storage, iphone_jpeg().data
        )
        await run_photo_details(db_engine)
        assert (await _row(db_engine, scene.media.id)).suggested_place == DAYTON_PLACE

        async with job_sessions(db_engine)() as db:
            await mark_capture_sources(db, [scene.media.id])
            await db.commit()

        row = await _row(db_engine, scene.media.id)
        assert row.from_capture is True
        assert row.suggested_taken_on is None
        assert row.suggested_place is None


class TestFailure:
    async def test_failing_strip_keeps_the_photo_held_back(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        db_engine: AsyncEngine,
        media_tripwire: WorldTripwire,
        storage: PhotoStorage,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Location in a layout the cleaner cannot rewrite: the same bytes fail
        every time, so the first attempt is the last."""

        def refuse(data: bytes) -> Any:
            raise UnhandledLayoutError("Location in an unhandled layout")

        monkeypatch.setattr(details_job, "strip_location", refuse)
        failed_before = _counter("failed")
        original = iphone_jpeg().data
        scene = await _confirmed(db_session, media_tripwire, storage, original)

        assert len(await run_photo_details(db_engine, refresh=db_session)) == 1

        job = await _job(db_engine, scene.media.id)
        assert job.status == STATUS_FAILED
        assert job.attempts == 1
        assert job.last_error is not None
        assert job.last_error.startswith("permanent: photo_layout_unhandled")
        row = await _row(db_engine, scene.media.id)
        assert row.prepared_at is None
        assert row.details_read_at is None
        assert row.suggested_place is None
        # The file with GPS was never released or rewritten.
        assert storage.writes == []
        assert storage.files[scene.path] == original
        assert await _sees(client, scene.other, scene) == NONE
        assert await _sees(client, scene.owner, scene) == ALL
        assert await _created_notes(db_session, scene) == []
        assert _counter("failed") == failed_before + 1

    async def test_unreadable_file_fails_and_stays_held_back(
        self,
        db_session: AsyncSession,
        db_engine: AsyncEngine,
        media_tripwire: WorldTripwire,
        storage: PhotoStorage,
    ) -> None:
        scene = await _confirmed(
            db_session, media_tripwire, storage, b"\xff\xd8\xff" + b"\x00" * 40
        )

        await run_photo_details(db_engine)

        job = await _job(db_engine, scene.media.id)
        assert job.status == STATUS_FAILED
        assert (await _row(db_engine, scene.media.id)).prepared_at is None

    async def test_storage_outage_retries_then_stays_held_back(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        db_engine: AsyncEngine,
        media_tripwire: WorldTripwire,
        storage: PhotoStorage,
    ) -> None:
        scene = await _confirmed(
            db_session, media_tripwire, storage, iphone_jpeg().data
        )
        storage.read_error = OSError("storage unavailable")
        job = await _job(db_engine, scene.media.id)

        for attempt in range(1, 6):
            assert await run_photo_details(db_engine) == [job.id]
            current = await _job(db_engine, scene.media.id)
            assert current.attempts == attempt
            if attempt < 5:
                assert current.status == STATUS_QUEUED
                assert current.last_error == "retryable: storage_unavailable"
                await _due_now(db_engine, job.id)

        assert (await _job(db_engine, scene.media.id)).status == STATUS_FAILED
        assert (await _row(db_engine, scene.media.id)).prepared_at is None
        await run_photo_details(db_engine, refresh=db_session)
        assert await _sees(client, scene.other, scene) == NONE

    async def test_old_versions_are_purged_before_release(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        db_engine: AsyncEngine,
        media_tripwire: WorldTripwire,
        storage: PhotoStorage,
    ) -> None:
        scene = await _confirmed(
            db_session, media_tripwire, storage, iphone_jpeg().data
        )

        await run_photo_details(db_engine, refresh=db_session)

        assert storage.purges == [scene.media.storage_path]
        assert (await _row(db_engine, scene.media.id)).prepared_at is not None

    async def test_a_clean_file_is_still_swept_so_a_retry_cannot_release_an_old_copy(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        db_engine: AsyncEngine,
        media_tripwire: WorldTripwire,
        storage: PhotoStorage,
    ) -> None:
        # A retry after "wrote the cleaned file, failed to delete the old
        # version" reads a file with nothing left to strip.
        scene = await _confirmed(db_session, media_tripwire, storage, plain_jpeg().data)

        await run_photo_details(db_engine, refresh=db_session)

        assert storage.writes == []
        assert storage.purges == [scene.media.storage_path]

    async def test_a_failed_purge_retries_and_keeps_the_photo_held_back(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        db_engine: AsyncEngine,
        media_tripwire: WorldTripwire,
        storage: PhotoStorage,
    ) -> None:
        scene = await _confirmed(
            db_session, media_tripwire, storage, iphone_jpeg().data
        )
        storage.purge_error = OSError("delete refused")
        job = await _job(db_engine, scene.media.id)

        assert await run_photo_details(db_engine) == [job.id]

        current = await _job(db_engine, scene.media.id)
        assert current.status == STATUS_QUEUED
        assert current.last_error == "retryable: storage_unavailable"
        assert (await _row(db_engine, scene.media.id)).prepared_at is None
        assert await _sees(client, scene.other, scene) == NONE

        # The outage ends: the retry releases the photo.
        storage.purge_error = None
        await _due_now(db_engine, job.id)
        await run_photo_details(db_engine, refresh=db_session)
        assert (await _row(db_engine, scene.media.id)).prepared_at is not None


class TestRerun:
    async def test_rerun_never_refills_a_dismissed_suggestion(
        self,
        db_session: AsyncSession,
        db_engine: AsyncEngine,
        media_tripwire: WorldTripwire,
        storage: PhotoStorage,
    ) -> None:
        scene = await _confirmed(
            db_session, media_tripwire, storage, iphone_jpeg().data
        )
        await run_photo_details(db_engine)
        first = await _row(db_engine, scene.media.id)
        assert first.suggested_taken_on is not None
        assert first.suggested_place is not None

        # The uploader dismisses both suggestions.
        async with job_sessions(db_engine)() as db:
            with media_tripwire.paused():
                await db.execute(
                    update(Media)
                    .where(Media.id == scene.media.id)
                    .values(suggested_taken_on=None, suggested_place=None)
                )
                await db.commit()
        # The job runs again, as after a lost lease, on the original file too.
        storage.put(scene.path, iphone_jpeg().data)
        job = await _job(db_engine, scene.media.id)
        await _due_now(db_engine, job.id, status=STATUS_QUEUED, attempts=0)

        assert await run_photo_details(db_engine) == [job.id]

        row = await _row(db_engine, scene.media.id)
        assert row.suggested_taken_on is None
        assert row.suggested_place is None
        assert row.details_read_at == first.details_read_at
        assert row.prepared_at == first.prepared_at
        # The file is cleaned again, but the photo is not announced again.
        assert read_details(storage.files[scene.path]).had_gps is False
        assert await _created_notes(db_session, scene) == ["media.created"]

    async def test_deleted_photo_ends_the_job_quietly(
        self,
        db_session: AsyncSession,
        db_engine: AsyncEngine,
        media_tripwire: WorldTripwire,
        storage: PhotoStorage,
    ) -> None:
        scene = await _confirmed(
            db_session, media_tripwire, storage, iphone_jpeg().data
        )
        job = await _job(db_engine, scene.media.id)
        async with job_sessions(db_engine)() as db:
            with media_tripwire.paused():
                media = await db.get(Media, scene.media.id)
                await db.delete(media)
                await db.commit()

        assert await run_photo_details(db_engine) == [job.id]
        assert (await _job(db_engine, scene.media.id)).status == STATUS_SUCCEEDED
        assert storage.writes == []


class TestNothingLeaks:
    async def test_no_coordinates_place_or_date_in_logs_or_columns(
        self,
        db_session: AsyncSession,
        db_engine: AsyncEngine,
        media_tripwire: WorldTripwire,
        storage: PhotoStorage,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        scene = await _confirmed(
            db_session, media_tripwire, storage, iphone_jpeg().data
        )
        caplog.set_level(logging.DEBUG)

        await run_photo_details(db_engine)

        lat, lon = DAYTON
        coordinates = (f"{lat:.2f}", f"{abs(lon):.2f}", "39,45", "84,11")
        place_and_date = (
            "Dayton",
            "Ohio",
            "2018-07-14",
            "2018:07:14",
            "2018, 7, 14",
            "14 July",
        )
        read = [r for r in caplog.records if r.getMessage() == "photo.details.read"]
        assert len(read) == 1
        assert read[0].__dict__["media_id"] == str(scene.media.id)
        assert read[0].__dict__["had_date"] is True
        assert read[0].__dict__["had_gps"] is True
        assert read[0].__dict__["stripped"] is True
        assert caplog.records
        for record in caplog.records:
            text = (
                record.getMessage()
                + " "
                + " ".join(repr(v) for v in record.__dict__.values())
            )
            # Coordinates reach no log at all, not even the database driver's.
            for value in coordinates:
                assert value not in text, (record.name, value)
            # The stored suggestions show up only in the test database
            # driver's own DEBUG lines (the statement writing the columns).
            if record.name.startswith(("aiosqlite", "sqlalchemy")):
                continue
            for value in place_and_date:
                assert value not in text, (record.name, value)

        # Only the town-level place and the date are kept, in their own columns.
        row = await _row(db_engine, scene.media.id)
        kept = {
            column.name: getattr(row, column.key)
            for column in Media.__table__.columns
            if column.key not in ("suggested_place", "suggested_taken_on")
        }
        for value in kept.values():
            for needle in (f"{lat:.2f}", f"{abs(lon):.2f}", "Dayton"):
                assert needle not in str(value)

    async def test_span_carries_flags_only(
        self,
        db_session: AsyncSession,
        db_engine: AsyncEngine,
        media_tripwire: WorldTripwire,
        storage: PhotoStorage,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        exporter = InMemorySpanExporter()
        provider = TracerProvider()
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        monkeypatch.setattr(details_job, "tracer", provider.get_tracer("test"))
        scene = await _confirmed(
            db_session, media_tripwire, storage, iphone_jpeg().data
        )

        await run_photo_details(db_engine)

        (span,) = [
            s for s in exporter.get_finished_spans() if s.name == "photo.details"
        ]
        attributes = dict(span.attributes or {})
        assert attributes == {
            "media_id": str(scene.media.id),
            "from_capture": False,
            "format": "jpeg",
            "had_date": True,
            "had_gps": True,
            "stripped": True,
            "released": True,
        }
