"""Media and attachments in the World snapshot and sync (story-attachments D6).

Covers the scenarios the ``story-attachments`` change adds to or modifies in the
``world-snapshot`` spec: media in the one-request read, media visibility
(sources on drafts, ``personal`` stories, the gallery), media resolving its own
references with a stable content address, and media and attachments in
incremental sync. Writes go through the services with the media and story
tripwires armed, so every write path notes its change.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.associations import StoryLegacy
from app.models.legacy import Legacy
from app.models.media import Media
from app.models.story import Story
from app.models.story_attachment import StoryAttachment
from app.models.user import User
from app.schemas.media import MediaUpdate
from app.schemas.world import PageRange
from app.services import attachments as attachment_service
from app.services import media as media_service
from app.services import world_snapshot as ws
from app.services.world_media import in_legacy_scope
from tests.conftest import create_auth_headers_for_user
from tests.test_media_access import (
    _access,
    _legacy,
    _media,
    _member,
    _story,
    _user,
)
from tests.world_client import ClientState, unresolved_references, view_of
from tests.world_tripwire import WorldTripwire

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("media_tripwire", "story_tripwire"),
]

_WIRE: list[WorldTripwire] = []


@pytest.fixture(autouse=True)
def _wire(media_tripwire: WorldTripwire) -> None:
    _WIRE[:] = [media_tripwire]


def _seed() -> Any:
    """Seed rows directly without tripping the wire (writes under test run armed)."""
    return _WIRE[0].paused()


@dataclass
class Scene:
    legacy: Legacy
    creator: User  # creator; owns gallery photos, writes no stories
    author: User  # advocate; writes stories and attaches own photos
    reader: User  # advocate; the caller in most tests
    other: User  # advocate; writes `personal` stories
    outsider: User  # not a member


async def _scene(db: AsyncSession) -> Scene:
    with _seed():
        creator = await _user(db, "creator")
        legacy = await _legacy(db, "Snapshot Media Legacy", creator)
        author = await _user(db, "author")
        reader = await _user(db, "reader")
        other = await _user(db, "other")
        outsider = await _user(db, "outsider")
        for member in (author, reader, other):
            await _member(db, legacy, member, "advocate")
        await db.commit()
    return Scene(legacy, creator, author, reader, other, outsider)


async def _seed_story(
    db: AsyncSession,
    scene: Scene,
    author: User,
    *,
    visibility: str = "private",
    status: str = "published",
) -> Story:
    with _seed():
        story = await _story(
            db, author=author, legacy=scene.legacy, visibility=visibility, status=status
        )
        await db.commit()
    return story


async def _seed_media(
    db: AsyncSession, owner: User, *, galleries: tuple[Legacy, ...] = (), **kw: Any
) -> Media:
    with _seed():
        media = await _media(db, owner, galleries=galleries, **kw)
        await db.commit()
    return media


async def _attach(
    db: AsyncSession,
    story: Story,
    media: Media,
    author: User,
    *,
    role: str = "illustration",
    range: PageRange | None = None,
) -> None:
    """Attach through the service, armed, and commit."""
    await attachment_service.attach(db, story, media, role, None, range, author.id)
    await db.commit()


async def _detach(db: AsyncSession, story: Story, media: Media, author: User) -> None:
    await attachment_service.detach(db, story, media, author.id)
    await db.commit()


async def _get(
    client: AsyncClient,
    user: User,
    legacy: Legacy,
    query: str = "",
    *,
    etag: str | None = None,
) -> Response:
    headers = create_auth_headers_for_user(user)
    if etag:
        headers["If-None-Match"] = etag
    return await client.get(
        f"/api/world/v1/legacies/{legacy.id}/world{query}", headers=headers
    )


async def _full(client: AsyncClient, user: User, legacy: Legacy) -> dict[str, Any]:
    response = await _get(client, user, legacy)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    assert body["mode"] == "full"
    return body


async def _sync(
    client: AsyncClient, user: User, legacy: Legacy, cursor: str
) -> dict[str, Any]:
    response = await _get(client, user, legacy, f"?since={cursor}")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    assert body["mode"] == "delta"
    return body


def _ids(body: dict[str, Any], name: str) -> set[str]:
    return {item["id"] for item in body[name]}


def _story_of(body: dict[str, Any], story: Story) -> dict[str, Any]:
    return next(s for s in body["stories"] if s["id"] == str(story.id))


def _media_of(body: dict[str, Any], media: Media) -> dict[str, Any]:
    return next(m for m in body["media"] if m["id"] == str(media.id))


def _content_path(legacy: Legacy, media: Media) -> str:
    return f"/api/world/v1/legacies/{legacy.id}/media/{media.id}/content"


def _assert_media_resolves(body: dict[str, Any]) -> None:
    """Every attachment names returned media; every media owner is a user;
    every media item is in the gallery or on a returned story."""
    media = {m["id"]: m for m in body["media"]}
    users = _ids(body, "users")
    attached: set[str] = set()
    for story in body["stories"]:
        positions = [(a["position"], a["media_id"]) for a in story["attachments"]]
        assert positions == sorted(positions)
        for attachment in story["attachments"]:
            assert attachment["media_id"] in media
            attached.add(attachment["media_id"])
    for item in media.values():
        assert item["owner_id"] in users
        assert item["in_gallery"] or item["id"] in attached
        assert item["content_path"].endswith(f"/media/{item['id']}/content")


def _no_changed_items(body: dict[str, Any]) -> bool:
    return not any(
        body[name]
        for name in ("nodes", "claims", "stories", "media", "people", "users")
    )


class TestSnapshotMedia:
    async def test_member_reads_story_with_attached_photo(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        story = await _seed_story(db_session, scene, scene.author)
        photo = await _seed_media(db_session, scene.author)
        await _attach(
            db_session,
            story,
            photo,
            scene.author,
            role="source",
            range=PageRange(page=2),
        )

        body = await _full(client, scene.reader, scene.legacy)
        assert _story_of(body, story)["attachments"] == [
            {
                "media_id": str(photo.id),
                "role": "source",
                "position": 0,
                "range": {"page": 2},
            }
        ]
        item = _media_of(body, photo)
        assert item == {
            "id": str(photo.id),
            "owner_id": str(scene.author.id),
            "content_type": "image/jpeg",
            "filename": "photo.jpg",
            "size_bytes": 1024,
            "duration_ms": None,
            "caption": None,
            "date_taken": None,
            "location": None,
            "era": None,
            "in_gallery": False,
            "content_path": _content_path(scene.legacy, photo),
            "preparing": False,
            "created_at": item["created_at"],
        }
        # The photo's owner is in the user collection.
        assert {"id": str(scene.author.id), "name": scene.author.name} in body["users"]
        _assert_media_resolves(body)

    async def test_empty_legacy_has_no_media(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        # The reader's own photo, unattached and in no gallery, is not part of
        # this legacy's world even for its owner.
        await _seed_media(db_session, scene.reader)
        body = await _full(client, scene.reader, scene.legacy)
        assert body["stories"] == body["media"] == body["users"] == []

    async def test_non_member_gets_no_media(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        story = await _seed_story(db_session, scene, scene.author, visibility="public")
        photo = await _seed_media(db_session, scene.author, galleries=(scene.legacy,))
        await _attach(db_session, story, photo, scene.author)

        response = await _get(client, scene.outsider, scene.legacy)
        assert response.status_code == 403
        for secret in (str(photo.id), str(story.id), "media", "content_path"):
            assert secret not in response.text

    async def test_source_on_another_authors_draft_is_absent(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        draft = await _seed_story(db_session, scene, scene.author, status="draft")
        source = await _seed_media(db_session, scene.author)
        await _attach(db_session, draft, source, scene.author, role="source")

        body = await _full(client, scene.reader, scene.legacy)
        text = str(body)
        assert str(draft.id) not in text
        assert str(source.id) not in text
        assert body["media"] == []

        # The author sees their own draft with its source.
        own = await _full(client, scene.author, scene.legacy)
        assert [a["media_id"] for a in _story_of(own, draft)["attachments"]] == [
            str(source.id)
        ]
        assert _ids(own, "media") == {str(source.id)}
        _assert_media_resolves(own)

    async def test_attachments_limited_to_readable_stories_and_media(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        readable = await _seed_story(db_session, scene, scene.author)
        shown = await _seed_media(db_session, scene.author)
        await _attach(db_session, readable, shown, scene.author)
        personal = await _seed_story(
            db_session, scene, scene.other, visibility="personal"
        )
        hidden = await _seed_media(db_session, scene.other)
        await _attach(db_session, personal, hidden, scene.other)

        body = await _full(client, scene.reader, scene.legacy)
        assert [a["media_id"] for a in _story_of(body, readable)["attachments"]] == [
            str(shown.id)
        ]
        assert _ids(body, "media") == {str(shown.id)}
        text = str(body)
        assert str(personal.id) not in text
        assert str(hidden.id) not in text
        assert str(scene.other.id) not in text
        _assert_media_resolves(body)

        # The personal story's author sees it with its photo.
        own = await _full(client, scene.other, scene.legacy)
        assert [a["media_id"] for a in _story_of(own, personal)["attachments"]] == [
            str(hidden.id)
        ]
        _assert_media_resolves(own)

    async def test_attachment_not_made_by_the_media_owner_lists_for_its_owner(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        """The listing counts an attachment by anyone for a caller who may read
        the photo by another route (here the owner), and only for them
        (photo-intake D7, 6.2). The attachment itself grants nothing."""
        scene = await _scene(db_session)
        story = await _seed_story(db_session, scene, scene.author)
        planted = await _seed_media(db_session, scene.reader)
        with _seed():
            db_session.add(
                StoryAttachment(
                    story_id=story.id,
                    media_id=planted.id,
                    role="illustration",
                    position=0,
                    added_by=scene.author.id,  # not the media's owner
                )
            )
            await db_session.commit()

        body = await _full(client, scene.reader, scene.legacy)
        assert [a["media_id"] for a in _story_of(body, story)["attachments"]] == [
            str(planted.id)
        ]
        assert str(planted.id) in _ids(body, "media")
        _assert_media_resolves(body)

        # The attacher is a member who cannot read the photo any other way:
        # they see no trace of it.
        stranger = await _full(client, scene.other, scene.legacy)
        assert _story_of(stranger, story)["attachments"] == []
        assert str(planted.id) not in str(stranger)

    async def test_gallery_photo_is_listed_as_in_the_gallery(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        photo = await _seed_media(db_session, scene.creator, galleries=(scene.legacy,))

        body = await _full(client, scene.reader, scene.legacy)
        item = _media_of(body, photo)
        assert item["in_gallery"] is True
        assert item["content_path"] == _content_path(scene.legacy, photo)
        # The owner wrote no story; they are present because the photo names them.
        assert _ids(body, "users") == {str(scene.creator.id)}
        _assert_media_resolves(body)

    async def test_gallery_photo_on_a_personal_story_shows_without_the_story(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        personal = await _seed_story(
            db_session, scene, scene.other, visibility="personal"
        )
        photo = await _seed_media(db_session, scene.other, galleries=(scene.legacy,))
        await _attach(db_session, personal, photo, scene.other)

        body = await _full(client, scene.reader, scene.legacy)
        assert _media_of(body, photo)["in_gallery"] is True
        assert str(personal.id) not in str(body)
        assert body["stories"] == []
        _assert_media_resolves(body)

    async def test_unconfirmed_and_other_legacy_media_are_absent(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        with _seed():
            elsewhere = await _legacy(db_session, "Elsewhere", scene.creator)
            await _member(db_session, elsewhere, scene.reader, "advocate")
            await db_session.commit()
        pending = await _seed_media(
            db_session, scene.reader, galleries=(scene.legacy,), confirmed=False
        )
        foreign = await _seed_media(db_session, scene.reader, galleries=(elsewhere,))

        body = await _full(client, scene.reader, scene.legacy)
        assert body["media"] == []
        assert str(pending.id) not in str(body)
        assert str(foreign.id) not in str(body)

    async def test_repeated_read_is_stable_and_answers_304(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        story = await _seed_story(db_session, scene, scene.author)
        attached = await _seed_media(db_session, scene.author)
        await _attach(db_session, story, attached, scene.author)
        gallery = await _seed_media(
            db_session, scene.creator, galleries=(scene.legacy,)
        )

        first = await _get(client, scene.reader, scene.legacy)
        second = await _get(client, scene.reader, scene.legacy)
        assert first.headers["etag"] == second.headers["etag"]
        paths = [
            {m["id"]: m["content_path"] for m in r.json()["media"]}
            for r in (first, second)
        ]
        assert (
            paths[0]
            == paths[1]
            == {
                str(attached.id): _content_path(scene.legacy, attached),
                str(gallery.id): _content_path(scene.legacy, gallery),
            }
        )
        for path in paths[0].values():
            assert "?" not in path  # never a signed address

        repeat = await _get(
            client, scene.reader, scene.legacy, etag=first.headers["etag"]
        )
        assert repeat.status_code == 304
        assert repeat.content == b""


@dataclass
class Shared:
    """A story in two legacies and a photo in the first one's gallery."""

    home: Legacy  # Karen's legacy: holds the photo, story's primary legacy
    away: Legacy  # the story's second legacy
    uploader: User  # owns the photo; member of home only
    author: User  # member of home and away; writes the story
    both: User  # member of home and away (reads, may see the photo)
    away_only: User  # member of away only
    story: Story
    photo: Media


async def _shared(db: AsyncSession) -> Shared:
    with _seed():
        uploader = await _user(db, "uploader")
        author = await _user(db, "sharedauthor")
        both = await _user(db, "both")
        away_only = await _user(db, "awayonly")
        home = await _legacy(db, "Home Legacy", uploader)
        away = await _legacy(db, "Away Legacy", author)
        await _member(db, home, author, "advocate")
        await _member(db, home, both, "advocate")
        await _member(db, away, both, "advocate")
        await _member(db, away, away_only, "advocate")
        story = await _story(db, author=author, legacy=home, visibility="private")
        db.add(
            StoryLegacy(story_id=story.id, legacy_id=away.id, role="linked", position=1)
        )
        photo = await _media(db, uploader, galleries=(home,))
        await db.commit()
    return Shared(home, away, uploader, author, both, away_only, story, photo)


class TestNonOwnerAttachments:
    async def test_gallery_member_sees_the_photo_on_the_story(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        story = await _seed_story(db_session, scene, scene.author)
        photo = await _seed_media(db_session, scene.creator, galleries=(scene.legacy,))
        await _attach(db_session, story, photo, scene.author)

        body = await _full(client, scene.reader, scene.legacy)
        assert _story_of(body, story)["attachments"] == [
            {
                "media_id": str(photo.id),
                "role": "illustration",
                "position": 0,
                "range": None,
            }
        ]
        item = _media_of(body, photo)
        assert item["owner_id"] == str(scene.creator.id)
        assert item["in_gallery"] is True
        _assert_media_resolves(body)

    async def test_member_of_both_legacies_sees_it_through_the_other_gallery(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        shared = await _shared(db_session)
        await _attach(db_session, shared.story, shared.photo, shared.author)

        body = await _full(client, shared.both, shared.away)
        assert [
            a["media_id"] for a in _story_of(body, shared.story)["attachments"]
        ] == [str(shared.photo.id)]
        item = _media_of(body, shared.photo)
        assert item["in_gallery"] is False  # not in the away legacy's gallery
        assert item["content_path"] == _content_path(shared.away, shared.photo)
        _assert_media_resolves(body)

        # The away legacy's content route can serve it: it is on a story there.
        access = _access(shared.both, shared.away, "advocate")
        assert await in_legacy_scope(db_session, access, shared.photo)

    async def test_reader_outside_the_gallery_sees_no_trace(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        shared = await _shared(db_session)
        await _attach(db_session, shared.story, shared.photo, shared.author)

        body = await _full(client, shared.away_only, shared.away)
        assert _story_of(body, shared.story)["attachments"] == []
        assert body["media"] == []
        assert str(shared.photo.id) not in str(body)
        assert str(shared.uploader.id) not in str(body["users"])
        _assert_media_resolves(body)

    async def test_unseen_attachment_leaves_the_view_and_answers_304(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        shared = await _shared(db_session)
        first = await _get(client, shared.away_only, shared.away)
        assert first.status_code == 200
        etag = first.headers["etag"]

        await _attach(db_session, shared.story, shared.photo, shared.author)

        repeat = await _get(client, shared.away_only, shared.away, etag=etag)
        assert repeat.status_code == 304
        assert repeat.content == b""
        # Someone who can read the photo gets a changed view.
        seen = await _get(client, shared.both, shared.away)
        assert seen.status_code == 200
        assert str(shared.photo.id) in seen.text


class TestMediaSync:
    async def test_photo_attached_to_readable_story_syncs(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        story = await _seed_story(db_session, scene, scene.author)
        before = await _full(client, scene.reader, scene.legacy)
        photo = await _seed_media(db_session, scene.author)
        await _attach(db_session, story, photo, scene.author)

        delta = await _sync(client, scene.reader, scene.legacy, before["cursor"])
        assert _ids(delta, "stories") == {str(story.id)}
        assert [a["media_id"] for a in _story_of(delta, story)["attachments"]] == [
            str(photo.id)
        ]
        assert _ids(delta, "media") == {str(photo.id)}
        assert str(scene.author.id) in _ids(delta, "users")
        assert delta["present"]["media"] == [str(photo.id)]

        state = ClientState()
        state.apply(before)
        state.apply(delta)
        assert state.missing == [] and unresolved_references(state) == []
        assert state.collections() == view_of(
            await _full(client, scene.reader, scene.legacy)
        )

    async def test_photo_detached_leaves_the_visible_identifiers(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        story = await _seed_story(db_session, scene, scene.author)
        photo = await _seed_media(db_session, scene.author)
        await _attach(db_session, story, photo, scene.author)
        before = await _full(client, scene.reader, scene.legacy)
        assert str(photo.id) in _ids(before, "media")

        await _detach(db_session, story, photo, scene.author)

        delta = await _sync(client, scene.reader, scene.legacy, before["cursor"])
        assert str(photo.id) not in delta["present"]["media"]
        assert delta["media"] == []
        assert _story_of(delta, story)["attachments"] == []

        state = ClientState()
        state.apply(before)
        state.apply(delta)
        assert state.missing == [] and unresolved_references(state) == []
        assert state.collections() == view_of(
            await _full(client, scene.reader, scene.legacy)
        )

    async def test_photo_attached_to_another_members_personal_story_is_silent(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        readable = await _seed_story(db_session, scene, scene.author)
        personal = await _seed_story(
            db_session, scene, scene.other, visibility="personal"
        )
        before_response = await _get(client, scene.reader, scene.legacy)
        before = before_response.json()
        head = await ws.read_head(db_session, scene.legacy.id)

        photo = await _seed_media(db_session, scene.other)
        await _attach(db_session, personal, photo, scene.other)
        # The change was noted (the log moved), yet the reader cannot see it.
        assert await ws.read_head(db_session, scene.legacy.id) > head

        repeat = await _get(
            client, scene.reader, scene.legacy, etag=before_response.headers["etag"]
        )
        assert repeat.status_code == 304

        delta = await _sync(client, scene.reader, scene.legacy, before["cursor"])
        assert _no_changed_items(delta)
        assert delta["present"]["stories"] == [str(readable.id)]
        assert delta["present"]["media"] == []
        assert str(photo.id) not in str(delta)

        # The author of the personal story is told.
        own_before = await _full(client, scene.other, scene.legacy)
        assert str(photo.id) in _ids(own_before, "media")

    async def test_gallery_photo_attached_to_hidden_story_is_silent(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        """Attaching a photo already in the gallery to a story the caller cannot
        read resends nothing and leaves ``present`` as it was (found in 7.1)."""
        scene = await _scene(db_session)
        personal = await _seed_story(
            db_session, scene, scene.other, visibility="personal"
        )
        photo = await _seed_media(db_session, scene.other, galleries=(scene.legacy,))
        before = await _full(client, scene.reader, scene.legacy)
        assert _ids(before, "media") == {str(photo.id)}
        head = await ws.read_head(db_session, scene.legacy.id)

        await _attach(db_session, personal, photo, scene.other)
        assert await ws.read_head(db_session, scene.legacy.id) > head  # noted

        # No If-None-Match: the sync response itself must not move.
        delta = await _sync(client, scene.reader, scene.legacy, before["cursor"])
        assert _no_changed_items(delta)
        assert delta["media"] == [] and delta["users"] == []
        assert delta["present"]["media"] == [str(photo.id)]
        assert delta["present"]["stories"] == []

    async def test_gallery_media_change_syncs_in_its_current_form(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        photo = await _seed_media(db_session, scene.creator, galleries=(scene.legacy,))
        before = await _full(client, scene.reader, scene.legacy)

        await media_service.update_media(
            db_session, scene.creator.id, photo.id, MediaUpdate(caption="At the lake")
        )

        delta = await _sync(client, scene.reader, scene.legacy, before["cursor"])
        assert [m["caption"] for m in delta["media"]] == ["At the lake"]
        assert _ids(delta, "users") == {str(scene.creator.id)}
        assert delta["stories"] == []
        assert delta["present"]["media"] == [str(photo.id)]


async def test_build_delta_brings_media_of_changed_stories_and_their_owners() -> None:
    """A changed story brings its attached media; a hidden media id brings nothing."""
    from datetime import UTC, datetime
    from uuid import uuid4

    from app.schemas.world import (
        WorldAttachment,
        WorldLegacy,
        WorldMedia,
        WorldStory,
        WorldUser,
        WorldView,
        WorldViewer,
    )

    now = datetime.now(UTC)
    legacy_id, author, owner = uuid4(), uuid4(), uuid4()
    attached, gallery = uuid4(), uuid4()

    def media(media_id: UUID, owner_id: UUID, in_gallery: bool) -> WorldMedia:
        return WorldMedia(
            id=media_id,
            owner_id=owner_id,
            content_type="image/jpeg",
            filename="p.jpg",
            size_bytes=1,
            in_gallery=in_gallery,
            content_path=f"/x/{media_id}",
            created_at=now,
        )

    story = WorldStory(
        id=uuid4(),
        title="T",
        author_id=author,
        visibility="private",
        status="published",
        created_at=now,
        attachments=[WorldAttachment(media_id=attached, role="source", position=0)],
    )
    view = WorldView(
        legacy=WorldLegacy(id=legacy_id, name="L"),
        viewer=WorldViewer(role="advocate", can_review=True),
        nodes=[],
        claims=[],
        stories=[story],
        media=[media(attached, author, False), media(gallery, owner, True)],
        people=[],
        users=[WorldUser(id=author, name="A"), WorldUser(id=owner, name="O")],
    )

    delta = ws.build_delta(
        view, ws.ChangedIds(stories={story.id}, media={uuid4()}), cursor="c"
    )
    assert [m.id for m in delta.media] == [attached]
    assert [u.id for u in delta.users] == [author]
    assert delta.present is not None
    assert delta.present.media == [attached, gallery]

    gallery_only = ws.build_delta(view, ws.ChangedIds(media={gallery}), cursor="c")
    assert gallery_only.stories == []
    assert [m.id for m in gallery_only.media] == [gallery]
    assert [u.id for u in gallery_only.users] == [owner]
