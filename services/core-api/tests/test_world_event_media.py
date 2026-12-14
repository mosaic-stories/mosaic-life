"""Media in the event stream (``story-attachments`` task 7.2, ``world-events`` spec).

``media.created``, ``media.updated`` and ``media.removed`` name only media the
subscriber can read; anything else is a bare ``sync`` or nothing. A photo
attached to a story is announced as that story's ``story.updated``. Writes go
through the services with the media and story tripwires armed.
"""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.models.legacy import Legacy
from app.models.media import Media
from app.models.story import Story
from app.models.user import User
from app.schemas.media import MediaUpdate
from app.services import attachments as attachment_service
from app.services import media as media_service
from app.services import world_events as svc
from app.services import world_snapshot as ws
from app.services.world_events import ServerSentEvent, Subscriber, WorldEventWatcher
from tests.photo_details_support import run_photo_details, use_photo_storage
from tests.test_media_access import _legacy, _media, _member, _story, _user
from tests.test_media_world_changes import _Storage
from tests.world_tripwire import WorldTripwire

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("media_tripwire", "story_tripwire"),
]


@pytest_asyncio.fixture
async def watcher(db_engine: Any) -> AsyncGenerator[WorldEventWatcher, None]:
    w = WorldEventWatcher(
        async_sessionmaker(db_engine, expire_on_commit=False), poll_interval=2
    )
    svc.set_watcher(w)
    yield w
    svc.set_watcher(None)


@pytest.fixture(autouse=True)
def _storage(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(media_service, "get_storage_adapter", lambda: _Storage())


@dataclass
class Scene:
    legacy: Legacy
    creator: User
    author: User  # advocate; writes stories, owns the photos
    reader: User  # advocate; the subscriber in most tests


async def _scene(db: AsyncSession, wire: WorldTripwire) -> Scene:
    with wire.paused():
        creator = await _user(db, "creator")
        legacy = await _legacy(db, "Event Media Legacy", creator)
        author = await _user(db, "author")
        reader = await _user(db, "reader")
        for member in (author, reader):
            await _member(db, legacy, member, "advocate")
        await db.commit()
    return Scene(legacy, creator, author, reader)


async def _connect(
    db: AsyncSession, scene: Scene, user: User, *, resume: str | None = None
) -> Subscriber:
    sub = Subscriber(
        user_id=user.id,
        legacy_id=scene.legacy.id,
        role="advocate",
        can_review=True,
        last_event_id=resume,
        observed_version=await ws.read_head(db, scene.legacy.id),
    )
    if resume is None:
        await svc.establish_baseline(sub)
    return sub


def _names(events: list[ServerSentEvent]) -> list[str]:
    return [e.event for e in events]


def _refs(events: list[ServerSentEvent]) -> list[dict[str, str]]:
    return [json.loads(e.data)["ref"] for e in events if e.data != "{}"]


async def _story_for(
    db: AsyncSession, wire: WorldTripwire, scene: Scene, **kw: Any
) -> Story:
    with wire.paused():
        story = await _story(db, author=scene.author, legacy=scene.legacy, **kw)
        await db.commit()
    return story


async def _photo(
    db: AsyncSession, wire: WorldTripwire, owner: User, **kw: Any
) -> Media:
    with wire.paused():
        media = await _media(db, owner, **kw)
        await db.commit()
    return media


class TestMediaEvents:
    async def test_a_photo_added_to_the_gallery_is_media_created(
        self,
        watcher: WorldEventWatcher,
        db_session: AsyncSession,
        db_engine: AsyncEngine,
        media_tripwire: WorldTripwire,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        storage = use_photo_storage(monkeypatch)
        scene = await _scene(db_session, media_tripwire)
        pending = await _photo(
            db_session,
            media_tripwire,
            scene.author,
            galleries=(scene.legacy,),
            confirmed=False,
        )
        with media_tripwire.paused():
            pending.size_bytes = storage.default_size
            await db_session.commit()
        media_id = pending.id
        sub = await _connect(db_session, scene, scene.reader)

        # A new photo is announced once it is prepared (photo-intake D4).
        await media_service.confirm_upload(db_session, scene.author.id, media_id)
        assert await svc.on_wake(sub) == []
        await run_photo_details(db_engine, refresh=db_session)

        events = await svc.on_wake(sub)
        assert _names(events) == ["media.created"]
        assert _refs(events) == [{"type": "media", "id": str(media_id)}]
        assert await svc.on_wake(sub) == []

    async def test_a_gallery_caption_change_is_media_updated(
        self,
        watcher: WorldEventWatcher,
        db_session: AsyncSession,
        media_tripwire: WorldTripwire,
    ) -> None:
        scene = await _scene(db_session, media_tripwire)
        photo = await _photo(
            db_session, media_tripwire, scene.author, galleries=(scene.legacy,)
        )
        media_id = photo.id
        sub = await _connect(db_session, scene, scene.reader)

        await media_service.update_media(
            db_session, scene.author.id, media_id, MediaUpdate(caption="At the lake")
        )

        events = await svc.on_wake(sub)
        assert _names(events) == ["media.updated"]
        assert _refs(events) == [{"type": "media", "id": str(media_id)}]

    async def test_a_gallery_delete_is_media_removed(
        self,
        watcher: WorldEventWatcher,
        db_session: AsyncSession,
        media_tripwire: WorldTripwire,
    ) -> None:
        scene = await _scene(db_session, media_tripwire)
        photo = await _photo(
            db_session, media_tripwire, scene.author, galleries=(scene.legacy,)
        )
        media_id = photo.id
        sub = await _connect(db_session, scene, scene.reader)

        await media_service.delete_media(db_session, scene.author.id, media_id)

        events = await svc.on_wake(sub)
        assert _names(events) == ["media.removed"]
        assert _refs(events) == [{"type": "media", "id": str(media_id)}]
        assert await svc.on_wake(sub) == []

    async def test_created_wins_over_updated_in_one_wake(
        self,
        watcher: WorldEventWatcher,
        db_session: AsyncSession,
        db_engine: AsyncEngine,
        media_tripwire: WorldTripwire,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        storage = use_photo_storage(monkeypatch)
        scene = await _scene(db_session, media_tripwire)
        pending = await _photo(
            db_session,
            media_tripwire,
            scene.author,
            galleries=(scene.legacy,),
            confirmed=False,
        )
        with media_tripwire.paused():
            pending.size_bytes = storage.default_size
            await db_session.commit()
        media_id = pending.id
        sub = await _connect(db_session, scene, scene.reader)

        await media_service.confirm_upload(db_session, scene.author.id, media_id)
        await run_photo_details(db_engine, refresh=db_session)
        await media_service.update_media(
            db_session, scene.author.id, media_id, MediaUpdate(caption="Both")
        )

        assert _names(await svc.on_wake(sub)) == ["media.created"]

    async def test_a_removal_after_a_resume_names_nothing(
        self,
        watcher: WorldEventWatcher,
        db_session: AsyncSession,
        media_tripwire: WorldTripwire,
    ) -> None:
        """A resumed stream does not know which media the member last held."""
        scene = await _scene(db_session, media_tripwire)
        photo = await _photo(
            db_session, media_tripwire, scene.author, galleries=(scene.legacy,)
        )
        media_id = photo.id
        before = await _connect(db_session, scene, scene.reader)
        assert before.digest is not None
        token = svc._cursor_for(
            before,
            version=before.evaluated_version,
            include_disputed=False,
            digest=before.digest,
        )
        await media_service.delete_media(db_session, scene.author.id, media_id)

        resumed = await _connect(db_session, scene, scene.reader, resume=token)
        events = await svc.on_wake(resumed)

        assert _names(events) == ["sync"] and events[0].data == "{}"


class TestAttachmentEvents:
    async def test_a_photo_attached_to_a_readable_story_is_story_updated(
        self,
        watcher: WorldEventWatcher,
        db_session: AsyncSession,
        media_tripwire: WorldTripwire,
    ) -> None:
        scene = await _scene(db_session, media_tripwire)
        story = await _story_for(db_session, media_tripwire, scene)
        photo = await _photo(db_session, media_tripwire, scene.author)
        sub = await _connect(db_session, scene, scene.reader)

        await attachment_service.attach(
            db_session, story, photo, "illustration", None, None, scene.author.id
        )
        await db_session.commit()

        events = await svc.on_wake(sub)
        assert _names(events) == ["story.updated"]
        assert _refs(events) == [{"type": "story", "id": str(story.id)}]

    async def test_a_photo_attached_to_a_draft_is_silent(
        self,
        watcher: WorldEventWatcher,
        db_session: AsyncSession,
        media_tripwire: WorldTripwire,
    ) -> None:
        scene = await _scene(db_session, media_tripwire)
        draft = await _story_for(db_session, media_tripwire, scene, status="draft")
        photo = await _photo(db_session, media_tripwire, scene.author)
        sub = await _connect(db_session, scene, scene.reader)
        head = await ws.read_head(db_session, scene.legacy.id)

        await attachment_service.attach(
            db_session, draft, photo, "source", None, None, scene.author.id
        )
        await db_session.commit()
        assert await ws.read_head(db_session, scene.legacy.id) > head  # noted

        assert await svc.on_wake(sub) == []

    async def test_the_author_of_the_draft_is_told_of_its_photo(
        self,
        watcher: WorldEventWatcher,
        db_session: AsyncSession,
        media_tripwire: WorldTripwire,
    ) -> None:
        scene = await _scene(db_session, media_tripwire)
        draft = await _story_for(db_session, media_tripwire, scene, status="draft")
        photo = await _photo(db_session, media_tripwire, scene.author)
        sub = await _connect(db_session, scene, scene.author)

        await attachment_service.attach(
            db_session, draft, photo, "source", None, None, scene.author.id
        )
        await db_session.commit()

        assert _names(await svc.on_wake(sub)) == ["story.updated"]

    async def test_a_gallery_photo_attached_to_a_hidden_story_is_silent(
        self,
        watcher: WorldEventWatcher,
        db_session: AsyncSession,
        media_tripwire: WorldTripwire,
    ) -> None:
        scene = await _scene(db_session, media_tripwire)
        personal = await _story_for(
            db_session, media_tripwire, scene, visibility="personal"
        )
        photo = await _photo(
            db_session, media_tripwire, scene.author, galleries=(scene.legacy,)
        )
        sub = await _connect(db_session, scene, scene.reader)

        await attachment_service.attach(
            db_session, personal, photo, "illustration", None, None, scene.author.id
        )
        await db_session.commit()

        assert await svc.on_wake(sub) == []


class TestUnreadableMedia:
    async def test_a_change_to_media_the_subscriber_cannot_read_is_silent(
        self,
        watcher: WorldEventWatcher,
        db_session: AsyncSession,
        media_tripwire: WorldTripwire,
    ) -> None:
        scene = await _scene(db_session, media_tripwire)
        draft = await _story_for(db_session, media_tripwire, scene, status="draft")
        photo = await _photo(db_session, media_tripwire, scene.author)
        media_id = photo.id
        await attachment_service.attach(
            db_session, draft, photo, "source", None, None, scene.author.id
        )
        await db_session.commit()
        sub = await _connect(db_session, scene, scene.reader)
        head = await ws.read_head(db_session, scene.legacy.id)

        await media_service.update_media(
            db_session, scene.author.id, media_id, MediaUpdate(caption="Private")
        )
        assert await ws.read_head(db_session, scene.legacy.id) > head  # noted
        assert await svc.on_wake(sub) == []

        await media_service.delete_media(db_session, scene.author.id, media_id)
        assert await svc.on_wake(sub) == []
