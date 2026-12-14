"""Another member's gallery photo on a story (photo-intake D7, task 6.1).

An author may attach, as an illustration only, a prepared photo another member
placed in the gallery of one of the story's legacies. The attachment grants no
read access, and the photo's owner keeps control: they may detach it from any
story they can read, and deleting it removes it everywhere.

Every test runs under both ``media_tripwire`` and ``story_tripwire``: a commit
that adds or removes an attachment without noting a change for each affected
legacy fails.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.associations import MediaLegacy, StoryLegacy
from app.models.legacy import Legacy
from app.models.legacy_link import LegacyLink
from app.models.media import Media
from app.models.story import Story
from app.models.story_attachment import StoryAttachment
from app.models.user import User
from app.models.world import WorldChange
from app.services import attachments as svc
from app.services import media as media_service
from app.services.media_access import can_read_media, require_media_read
from app.services.story_access import require_story_read_access
from app.services.world_media import list_readable_attachments
from tests.conftest import create_auth_headers_for_user
from tests.test_knowledge_ownership import enforce_foreign_keys  # noqa: F401
from tests.test_media_access import (
    _access,
    _legacy,
    _listed,
    _media,
    _member,
    _story,
    _user,
)
from tests.world_tripwire import WorldTripwire

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("media_tripwire", "story_tripwire"),
]


@dataclass
class Scene:
    legacy: Legacy
    author: User  # advocate, writes the story
    owner: User  # advocate, owns the gallery photo
    third: User  # advocate, neither author nor owner
    story: Story  # the author's published private story in `legacy`
    photo: Media  # the owner's photo in `legacy`'s gallery


async def _scene(db: AsyncSession, wire: WorldTripwire) -> Scene:
    with wire.paused():
        creator = await _user(db, "creator")
        legacy = await _legacy(db, "Karen", creator)
        author = await _user(db, "author")
        owner = await _user(db, "owner")
        third = await _user(db, "third")
        for user in (author, owner, third):
            await _member(db, legacy, user, "advocate")
        story = await _story(db, author=author, legacy=legacy)
        photo = await _media(db, owner, galleries=(legacy,))
        await db.commit()
    return Scene(legacy, author, owner, third, story, photo)


async def _rows(db: AsyncSession, story: Story) -> list[StoryAttachment]:
    result = await db.execute(
        select(StoryAttachment).where(StoryAttachment.story_id == story.id)
    )
    return list(result.scalars().all())


async def _story_notes(db: AsyncSession, legacy: Legacy) -> int:
    rows = await db.execute(
        select(WorldChange.id).where(
            WorldChange.legacy_id == legacy.id, WorldChange.kind == "story.updated"
        )
    )
    return len(rows.all())


async def _refused(db: AsyncSession, scene: Scene, media: Media, role: str) -> str:
    with pytest.raises(HTTPException) as exc:
        await svc.attach(db, scene.story, media, role, None, None, scene.author.id)
    assert exc.value.status_code == 422
    # Refused before anything is written, so the session needs no rollback.
    assert not db.new and not db.dirty
    return str(exc.value.detail)


class TestAttachGalleryPhoto:
    async def test_attaches_as_illustration_owned_by_uploader(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        scene = await _scene(db_session, media_tripwire)
        before = await _story_notes(db_session, scene.legacy)

        row = await svc.attach(
            db_session,
            scene.story,
            scene.photo,
            "illustration",
            None,
            None,
            scene.author.id,
        )
        await db_session.commit()

        assert (row.role, row.added_by) == ("illustration", scene.author.id)
        await db_session.refresh(scene.photo)
        assert scene.photo.owner_id == scene.owner.id
        assert await _story_notes(db_session, scene.legacy) == before + 1
        # Still in exactly the one gallery it was in.
        galleries = (
            (
                await db_session.execute(
                    select(MediaLegacy.legacy_id).where(
                        MediaLegacy.media_id == scene.photo.id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert galleries == [scene.legacy.id]

    async def test_gallery_of_a_second_story_legacy_counts(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        scene = await _scene(db_session, media_tripwire)
        with media_tripwire.paused():
            other = await _legacy(db_session, "Second", scene.owner)
            await _member(db_session, other, scene.author, "advocate")
            elsewhere = await _media(db_session, scene.owner, galleries=(other,))
            db_session.add(
                StoryLegacy(
                    story_id=scene.story.id,
                    legacy_id=other.id,
                    role="secondary",
                    position=1,
                )
            )
            await db_session.commit()
        assert await svc.can_attach_media(
            db_session, scene.story, elsewhere, scene.author.id
        )
        await svc.attach(
            db_session,
            scene.story,
            elsewhere,
            "illustration",
            None,
            None,
            scene.author.id,
        )
        await db_session.commit()
        assert len(await _rows(db_session, scene.story)) == 1

    async def test_outside_the_story_galleries_is_422(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        scene = await _scene(db_session, media_tripwire)
        with media_tripwire.paused():
            # In another legacy's gallery that the author belongs to: readable,
            # but in none of the story's galleries.
            other = await _legacy(db_session, "Other", scene.owner)
            await _member(db_session, other, scene.author, "advocate")
            elsewhere = await _media(db_session, scene.owner, galleries=(other,))
            # In no gallery at all: not readable by the author.
            loose = await _media(db_session, scene.owner)
            await db_session.commit()
        assert (await can_read_media(db_session, elsewhere, scene.author.id))[0]

        for media in (elsewhere, loose):
            detail = await _refused(db_session, scene, media, "illustration")
            # One answer for both, the same as for a missing id.
            assert detail == svc.MEDIA_NOT_ATTACHABLE
        assert await _rows(db_session, scene.story) == []

    async def test_source_role_is_422(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        scene = await _scene(db_session, media_tripwire)
        detail = await _refused(db_session, scene, scene.photo, "source")
        assert detail == svc.ONLY_AS_ILLUSTRATION
        assert await _rows(db_session, scene.story) == []

    async def test_reattaching_as_source_is_422(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        scene = await _scene(db_session, media_tripwire)
        await svc.attach(
            db_session,
            scene.story,
            scene.photo,
            "illustration",
            None,
            None,
            scene.author.id,
        )
        await db_session.commit()
        await _refused(db_session, scene, scene.photo, "source")
        rows = await _rows(db_session, scene.story)
        assert [r.role for r in rows] == ["illustration"]

    @pytest.mark.parametrize(
        "change",
        [
            {"prepared_at": None},
            {"confirmed_at": None, "prepared_at": None},
        ],
    )
    async def test_unprepared_or_unconfirmed_is_422(
        self,
        db_session: AsyncSession,
        media_tripwire: WorldTripwire,
        change: dict[str, Any],
    ) -> None:
        scene = await _scene(db_session, media_tripwire)
        with media_tripwire.paused():
            for key, value in change.items():
                setattr(scene.photo, key, value)
            await db_session.commit()
        # Held back from the author, so the answer says nothing more.
        detail = await _refused(db_session, scene, scene.photo, "illustration")
        assert detail == svc.MEDIA_NOT_ATTACHABLE

    @pytest.mark.parametrize(
        "change",
        [
            {"from_capture": True},
            {"content_type": "audio/mpeg", "filename": "voice.mp3"},
            {
                "content_type": "audio/webm",
                "consent": {"version": 1, "text": "ok"},
            },
            {"content_type": "video/mp4", "filename": "clip.mp4"},
        ],
    )
    async def test_not_a_gallery_photo_is_422(
        self,
        db_session: AsyncSession,
        media_tripwire: WorldTripwire,
        change: dict[str, Any],
    ) -> None:
        scene = await _scene(db_session, media_tripwire)
        with media_tripwire.paused():
            for key, value in change.items():
                setattr(scene.photo, key, value)
            await db_session.commit()
        detail = await _refused(db_session, scene, scene.photo, "illustration")
        assert detail == svc.NOT_A_GALLERY_PHOTO
        assert await _rows(db_session, scene.story) == []

    async def test_photo_used_as_a_source_elsewhere_is_422(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        scene = await _scene(db_session, media_tripwire)
        with media_tripwire.paused():
            owners = await _story(
                db_session, author=scene.owner, legacy=scene.legacy, status="draft"
            )
            db_session.add(
                StoryAttachment(
                    story_id=owners.id,
                    media_id=scene.photo.id,
                    role="source",
                    position=0,
                    added_by=scene.owner.id,
                )
            )
            await db_session.commit()
        detail = await _refused(db_session, scene, scene.photo, "illustration")
        assert detail == svc.NOT_A_GALLERY_PHOTO

    async def test_non_author_still_403(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        scene = await _scene(db_session, media_tripwire)
        with pytest.raises(HTTPException) as exc:
            await svc.attach(
                db_session,
                scene.story,
                scene.photo,
                "illustration",
                None,
                None,
                scene.third.id,
            )
        assert exc.value.status_code == 403

    async def test_media_side_rule_without_a_story(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        """The form recording captures use at create (photo-intake D9)."""
        scene = await _scene(db_session, media_tripwire)
        refuse = svc.media_attach_refusal
        legacies = [scene.legacy.id]
        assert await refuse(db_session, scene.photo, scene.author.id, legacies) is None
        assert (
            await refuse(db_session, scene.photo, scene.author.id, [uuid4()])
            == svc.MEDIA_NOT_ATTACHABLE
        )
        assert (
            await refuse(db_session, scene.photo, scene.author.id, [])
            == svc.MEDIA_NOT_ATTACHABLE
        )
        assert (
            await refuse(
                db_session, scene.photo, scene.author.id, legacies, role="source"
            )
            == svc.ONLY_AS_ILLUSTRATION
        )
        # The owner's own media needs no gallery.
        assert await refuse(db_session, scene.photo, scene.owner.id, []) is None


class TestGrantsNothing:
    async def test_linked_legacy_reader_sees_no_trace(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        scene = await _scene(db_session, media_tripwire)
        with media_tripwire.paused():
            receiver_creator = await _user(db_session, "receiver")
            receiver = await _legacy(db_session, "Pat", receiver_creator)
            db_session.add(
                LegacyLink(
                    person_id=receiver.person_id,
                    requester_legacy_id=receiver.id,
                    target_legacy_id=scene.legacy.id,
                    requested_by=receiver_creator.id,
                    status="active",
                    target_share_mode="all",
                )
            )
            # A control: the author's own photo on the same story.
            own = await _media(db_session, scene.author)
            await db_session.commit()
        for media in (own, scene.photo):
            await svc.attach(
                db_session,
                scene.story,
                media,
                "illustration",
                None,
                None,
                scene.author.id,
            )
        await db_session.commit()

        reader = receiver_creator.id
        await require_story_read_access(db_session, scene.story.id, reader)
        assert await can_read_media(db_session, own, reader) == (
            True,
            "story_reader",
        )
        assert await can_read_media(db_session, scene.photo, reader) == (
            False,
            "none",
        )
        with pytest.raises(HTTPException) as exc:
            await require_media_read(db_session, scene.photo.id, reader)
        assert exc.value.status_code == 404

        listed = await list_readable_attachments(
            db_session, _access(receiver_creator, receiver, "creator"), scene.story
        )
        assert [a.media.id for a in listed.attachments] == [own.id]

    async def test_story_reader_in_another_legacy_cannot_list_it(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        """The bulk rule also counts only the owner's attachments."""
        scene = await _scene(db_session, media_tripwire)
        with media_tripwire.paused():
            second = await _legacy(db_session, "Second", scene.author)
            reader = await _user(db_session, "reader")
            await _member(db_session, second, reader, "admirer")
            db_session.add(
                StoryLegacy(
                    story_id=scene.story.id,
                    legacy_id=second.id,
                    role="secondary",
                    position=1,
                )
            )
            await db_session.commit()
        await svc.attach(
            db_session,
            scene.story,
            scene.photo,
            "illustration",
            None,
            None,
            scene.author.id,
        )
        await db_session.commit()

        await require_story_read_access(db_session, scene.story.id, reader.id)
        assert not (await can_read_media(db_session, scene.photo, reader.id))[0]
        assert not await _listed(
            db_session, _access(reader, second, "admirer"), scene.photo
        )

    async def test_gallery_member_sees_it_on_the_story(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        scene = await _scene(db_session, media_tripwire)
        await svc.attach(
            db_session,
            scene.story,
            scene.photo,
            "illustration",
            None,
            None,
            scene.author.id,
        )
        await db_session.commit()
        listed = await list_readable_attachments(
            db_session, _access(scene.third, scene.legacy, "advocate"), scene.story
        )
        assert [(a.media.id, a.role) for a in listed.attachments] == [
            (scene.photo.id, "illustration")
        ]


class TestOwnerControl:
    async def _attached(self, db: AsyncSession, scene: Scene) -> None:
        await svc.attach(
            db, scene.story, scene.photo, "illustration", None, None, scene.author.id
        )
        await db.commit()

    async def test_owner_detaches_from_a_story_they_can_read(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        scene = await _scene(db_session, media_tripwire)
        await self._attached(db_session, scene)
        before = await _story_notes(db_session, scene.legacy)

        await svc.detach(db_session, scene.story, scene.photo, scene.owner.id)
        await db_session.commit()

        assert await _rows(db_session, scene.story) == []
        assert await _story_notes(db_session, scene.legacy) == before + 1
        # Still in the gallery.
        assert await db_session.scalar(
            select(MediaLegacy.legacy_id).where(MediaLegacy.media_id == scene.photo.id)
        )

    async def test_third_member_cannot_detach(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        scene = await _scene(db_session, media_tripwire)
        await self._attached(db_session, scene)
        with pytest.raises(HTTPException) as exc:
            await svc.detach(db_session, scene.story, scene.photo, scene.third.id)
        assert exc.value.status_code == 403
        assert len(await _rows(db_session, scene.story)) == 1

    async def test_owner_cannot_reach_another_authors_draft(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        scene = await _scene(db_session, media_tripwire)
        with media_tripwire.paused():
            draft = await _story(
                db_session, author=scene.author, legacy=scene.legacy, status="draft"
            )
            await db_session.commit()
        await svc.attach(
            db_session, draft, scene.photo, "illustration", None, None, scene.author.id
        )
        await db_session.commit()
        with pytest.raises(HTTPException) as exc:
            await svc.detach(db_session, draft, scene.photo, scene.owner.id)
        assert exc.value.status_code == 404
        assert len(await _rows(db_session, draft)) == 1

    async def test_owner_may_detach_only_their_own_media(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        scene = await _scene(db_session, media_tripwire)
        with media_tripwire.paused():
            authors = await _media(db_session, scene.author)
            await db_session.commit()
        await svc.attach(
            db_session,
            scene.story,
            authors,
            "illustration",
            None,
            None,
            scene.author.id,
        )
        await db_session.commit()
        with pytest.raises(HTTPException) as exc:
            await svc.detach(db_session, scene.story, authors, scene.owner.id)
        assert exc.value.status_code == 403

    @pytest.mark.usefixtures("enforce_foreign_keys")
    async def test_deleting_the_photo_removes_it_from_a_draft(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        scene = await _scene(db_session, media_tripwire)
        with media_tripwire.paused():
            draft = await _story(
                db_session, author=scene.author, legacy=scene.legacy, status="draft"
            )
            await db_session.commit()
        await svc.attach(
            db_session, draft, scene.photo, "illustration", None, None, scene.author.id
        )
        await db_session.commit()
        draft_id, content_before = draft.id, draft.content
        assert len(await _rows(db_session, draft)) == 1

        await media_service.delete_media(db_session, scene.owner.id, scene.photo.id)

        remaining = await db_session.execute(
            select(StoryAttachment.media_id).where(StoryAttachment.story_id == draft_id)
        )
        assert remaining.all() == []
        kept = await db_session.get(Story, draft_id, populate_existing=True)
        assert kept is not None and kept.content == content_before
        assert kept.status == "draft"


class TestRoutes:
    """The World routes apply the same rules (attachMedia, detachMedia)."""

    def _url(self, scene: Scene, media_id: Any) -> str:
        return (
            f"/api/world/v1/legacies/{scene.legacy.id}/stories/{scene.story.id}"
            f"/attachments/{media_id}"
        )

    async def test_attach_list_and_owner_detach(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        media_tripwire: WorldTripwire,
    ) -> None:
        scene = await _scene(db_session, media_tripwire)
        url = self._url(scene, scene.photo.id)
        h = create_auth_headers_for_user

        source = await client.put(url, json={"role": "source"}, headers=h(scene.author))
        assert source.status_code == 422
        put = await client.put(
            url, json={"role": "illustration"}, headers=h(scene.author)
        )
        assert put.status_code == 200, put.text
        assert put.json()["role"] == "illustration"

        listed = await client.get(
            f"/api/world/v1/legacies/{scene.legacy.id}/stories/{scene.story.id}"
            "/attachments",
            headers=h(scene.third),
        )
        assert [a["media"]["id"] for a in listed.json()["attachments"]] == [
            str(scene.photo.id)
        ]

        assert (await client.delete(url, headers=h(scene.third))).status_code == 403
        gone = await client.delete(url, headers=h(scene.owner))
        assert gone.status_code == 204
        assert await _rows(db_session, scene.story) == []

    async def test_missing_and_unattachable_answer_alike(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        media_tripwire: WorldTripwire,
    ) -> None:
        scene = await _scene(db_session, media_tripwire)
        with media_tripwire.paused():
            loose = await _media(db_session, scene.owner)
            await db_session.commit()
        h = create_auth_headers_for_user(scene.author)
        missing = await client.put(
            self._url(scene, uuid4()), json={"role": "illustration"}, headers=h
        )
        hidden = await client.put(
            self._url(scene, loose.id), json={"role": "illustration"}, headers=h
        )
        assert missing.status_code == hidden.status_code == 422
        assert missing.json() == hidden.json()

    async def test_detach_by_non_owner_of_missing_id_is_403(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        media_tripwire: WorldTripwire,
    ) -> None:
        """A non-author learns nothing about ids they do not own."""
        scene = await _scene(db_session, media_tripwire)
        h = create_auth_headers_for_user(scene.third)
        for media_id in (uuid4(), scene.photo.id):
            response = await client.delete(self._url(scene, media_id), headers=h)
            assert response.status_code == 403
