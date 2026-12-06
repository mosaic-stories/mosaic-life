"""The attachment service (story-attachments D2, D6, tasks 5.1 and 5.2).

Every test runs under both ``media_tripwire`` and ``story_tripwire``: a commit
that adds or removes an attachment, or changes a story's title, visibility,
status or legacies, without noting a change for each affected legacy fails.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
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
from app.schemas.world import (
    AttachmentWrite,
    PageRange,
    SpanRange,
    WorldAttachment,
    media_content_path,
    parse_attachment_range,
    world_attachment,
    world_media,
)
from app.services import attachments as svc
from app.services.media_access import can_read_media
from app.services.story_access import require_story_read_access
from tests.test_media_access import _legacy, _media, _member, _story, _user
from tests.world_tripwire import WorldChangeNotNoted, WorldTripwire

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("media_tripwire", "story_tripwire"),
]


async def _scene(db: AsyncSession) -> tuple[User, Legacy, Story]:
    author = await _user(db, "author")
    legacy = await _legacy(db, "Legacy", author)
    story = await _story(db, author=author, legacy=legacy)
    await db.commit()
    return author, legacy, story


async def _rows(db: AsyncSession, story: Story) -> list[StoryAttachment]:
    result = await db.execute(
        select(StoryAttachment)
        .where(StoryAttachment.story_id == story.id)
        .order_by(StoryAttachment.position)
    )
    return list(result.scalars().all())


async def _kinds(db: AsyncSession, legacy: Legacy) -> list[tuple[str, str]]:
    rows = await db.execute(
        select(WorldChange.kind, WorldChange.ref_type)
        .where(WorldChange.legacy_id == legacy.id)
        .order_by(WorldChange.id)
    )
    return [(k, t) for k, t in rows.all()]


class TestRangeSchema:
    async def test_span_and_page_parse(self) -> None:
        assert parse_attachment_range({"start_ms": 0, "end_ms": 5}) == SpanRange(
            start_ms=0, end_ms=5
        )
        assert parse_attachment_range({"page": 3}) == PageRange(page=3)
        assert parse_attachment_range(None) is None

    @pytest.mark.parametrize(
        "raw",
        [
            {"start_ms": 5, "end_ms": 5},
            {"start_ms": 6, "end_ms": 5},
            {"start_ms": -1, "end_ms": 5},
            {"page": 0},
            {"start_ms": 0},
            {"start_ms": 0, "end_ms": 5, "page": 1},
            {"page": 1, "extra": 1},
            {},
        ],
    )
    async def test_malformed_rejected(self, raw: dict[str, int]) -> None:
        with pytest.raises(ValidationError):
            parse_attachment_range(raw)

    async def test_write_body(self) -> None:
        body = AttachmentWrite.model_validate({"role": "source", "range": {"page": 2}})
        assert body.position is None and body.range == PageRange(page=2)
        with pytest.raises(ValidationError):
            AttachmentWrite.model_validate({"role": "other"})
        with pytest.raises(ValidationError):
            AttachmentWrite.model_validate({"role": "source", "position": -1})


class TestBuilders:
    async def test_world_media_and_attachment(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            author, legacy, story = await _scene(db_session)
            media = await _media(db_session, author, galleries=(legacy,))
        built = world_media(media, legacy.id, in_gallery=True)
        assert built.content_path == (
            f"/api/world/v1/legacies/{legacy.id}/media/{media.id}/content"
        )
        assert built.content_path == media_content_path(legacy.id, media.id)
        assert built.in_gallery and built.owner_id == author.id

        row = StoryAttachment(
            story_id=story.id,
            media_id=media.id,
            role="source",
            position=2,
            range={"page": 4},
            added_by=author.id,
        )
        assert world_attachment(row) == WorldAttachment(
            media_id=media.id, role="source", position=2, range=PageRange(page=4)
        )


class TestAttach:
    async def test_append_positions_and_notes(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            author, legacy, story = await _scene(db_session)
            first = await _media(db_session, author)
            second = await _media(db_session, author)
            await db_session.commit()

        a = await svc.attach(
            db_session, story, first, "illustration", None, None, author.id
        )
        b = await svc.attach(db_session, story, second, "source", None, None, author.id)
        await db_session.commit()
        assert (a.position, b.position) == (0, 1)
        assert a.added_by == author.id

        kinds = await _kinds(db_session, legacy)
        assert ("story.updated", "story") in kinds
        assert not [k for k in kinds if k[1] == "media"]
        # Attaching never adds to a gallery.
        assert (await db_session.execute(select(MediaLegacy))).first() is None

    async def test_upsert_updates_role_position_range(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            author, _, story = await _scene(db_session)
            media = await _media(db_session, author)
            await db_session.commit()

        await svc.attach(
            db_session, story, media, "illustration", None, None, author.id
        )
        await db_session.commit()
        await svc.attach(
            db_session,
            story,
            media,
            "source",
            7,
            SpanRange(start_ms=10, end_ms=20),
            author.id,
        )
        await db_session.commit()
        rows = await _rows(db_session, story)
        assert len(rows) == 1
        assert (rows[0].role, rows[0].position, rows[0].range) == (
            "source",
            7,
            {"start_ms": 10, "end_ms": 20},
        )

        # Re-attaching without a position keeps the old one.
        await svc.attach(db_session, story, media, "source", None, None, author.id)
        await db_session.commit()
        rows = await _rows(db_session, story)
        assert (rows[0].position, rows[0].range) == (7, None)

    async def test_append_after_gap_uses_max_plus_one(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            author, _, story = await _scene(db_session)
            first = await _media(db_session, author)
            second = await _media(db_session, author)
            await db_session.commit()
        await svc.attach(db_session, story, first, "source", 9, None, author.id)
        row = await svc.attach(
            db_session, story, second, "source", None, None, author.id
        )
        await db_session.commit()
        assert row.position == 10

    async def test_dict_range_validated(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            author, _, story = await _scene(db_session)
            media = await _media(db_session, author)
            await db_session.commit()
        for bad in (
            {"start_ms": 9, "end_ms": 3},
            {"page": 0},
            {"page": 1, "start_ms": 0},
        ):
            with pytest.raises(HTTPException) as exc:
                await svc.attach(
                    db_session, story, media, "source", None, bad, author.id
                )
            assert exc.value.status_code == 422
        assert await _rows(db_session, story) == []

    async def test_limit(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            author, _, story = await _scene(db_session)
            items = [await _media(db_session, author) for _ in range(51)]
            await db_session.commit()
        for item in items[:50]:
            await svc.attach(
                db_session, story, item, "illustration", None, None, author.id
            )
        await db_session.commit()

        with pytest.raises(HTTPException) as exc:
            await svc.attach(
                db_session, story, items[50], "illustration", None, None, author.id
            )
        assert exc.value.status_code == 422
        assert len(await _rows(db_session, story)) == 50
        # Updating one already attached is still allowed at the limit.
        await svc.attach(db_session, story, items[0], "source", None, None, author.id)
        await db_session.commit()
        assert len(await _rows(db_session, story)) == 50

    async def test_non_author_forbidden(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            author, legacy, story = await _scene(db_session)
            other = await _user(db_session, "other")
            await _member(db_session, legacy, other, "advocate")
            media = await _media(db_session, other)
            await db_session.commit()
        with pytest.raises(HTTPException) as exc:
            await svc.attach(db_session, story, media, "source", None, None, other.id)
        assert exc.value.status_code == 403
        assert await _rows(db_session, story) == []

    async def test_other_authors_draft_is_404(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            author = await _user(db_session, "author")
            other = await _user(db_session, "other")
            legacy = await _legacy(db_session, "L", author)
            await _member(db_session, legacy, other, "advocate")
            draft = await _story(
                db_session, author=author, legacy=legacy, status="draft"
            )
            media = await _media(db_session, other)
            await db_session.commit()
        with pytest.raises(HTTPException) as exc:
            await svc.attach(db_session, draft, media, "source", None, None, other.id)
        assert exc.value.status_code == 404

    async def test_someone_elses_media_422(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            author, legacy, story = await _scene(db_session)
            other = await _user(db_session, "other")
            await _member(db_session, legacy, other, "advocate")
            theirs = await _media(db_session, other, galleries=(legacy,))
            await db_session.commit()
        with pytest.raises(HTTPException) as exc:
            await svc.attach(db_session, story, theirs, "source", None, None, author.id)
        assert exc.value.status_code == 422
        assert await _rows(db_session, story) == []

    async def test_unconfirmed_media_422(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            author, _, story = await _scene(db_session)
            pending = await _media(db_session, author, confirmed=False)
            await db_session.commit()
        with pytest.raises(HTTPException) as exc:
            await svc.attach(
                db_session, story, pending, "source", None, None, author.id
            )
        assert exc.value.status_code == 422

    async def test_invalid_role_and_position_422(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            author, _, story = await _scene(db_session)
            media = await _media(db_session, author)
            await db_session.commit()
        for role, position in (("cover", None), ("source", -1)):
            with pytest.raises(HTTPException) as exc:
                await svc.attach(
                    db_session, story, media, role, position, None, author.id
                )
            assert exc.value.status_code == 422


class TestDetach:
    async def test_detach_removes_and_notes(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            author, legacy, story = await _scene(db_session)
            media = await _media(db_session, author)
            await db_session.commit()
        await svc.attach(db_session, story, media, "source", None, None, author.id)
        await db_session.commit()
        before = len(await _kinds(db_session, legacy))

        await svc.detach(db_session, story, media, author.id)
        await db_session.commit()
        assert await _rows(db_session, story) == []
        added = (await _kinds(db_session, legacy))[before:]
        assert added == [("story.updated", "story")]  # and nothing for the media
        # The media itself survives.
        assert await db_session.get(Media, media.id) is not None

    async def test_detach_missing_is_404(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            author, _, story = await _scene(db_session)
            media = await _media(db_session, author)
            await db_session.commit()
        with pytest.raises(HTTPException) as exc:
            await svc.detach(db_session, story, media, author.id)
        assert exc.value.status_code == 404

    async def test_non_author_cannot_detach(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            author, legacy, story = await _scene(db_session)
            other = await _user(db_session, "other")
            await _member(db_session, legacy, other, "advocate")
            media = await _media(db_session, author)
            await db_session.commit()
        await svc.attach(db_session, story, media, "source", None, None, author.id)
        await db_session.commit()
        with pytest.raises(HTTPException) as exc:
            await svc.detach(db_session, story, media, other.id)
        assert exc.value.status_code == 403
        assert len(await _rows(db_session, story)) == 1


async def _galleries(db: AsyncSession, media: Media) -> list[MediaLegacy]:
    result = await db.execute(
        select(MediaLegacy).where(MediaLegacy.media_id == media.id)
    )
    return list(result.scalars().all())


async def _second_legacy(db: AsyncSession, story: Story, legacy: Legacy) -> None:
    db.add(
        StoryLegacy(
            story_id=story.id, legacy_id=legacy.id, role="secondary", position=1
        )
    )
    await db.flush()


class TestTripwiresArmed:
    """Both wires are live in this module, so the tests below are not vacuous.

    The wires resolve legacies only from rows the session holds, so each check
    loads the story's legacy rows first, as ``attach`` and ``detach`` do through
    ``require_story_write_access``.
    """

    async def test_unnoted_story_title_change_trips(
        self, db_session: AsyncSession, story_tripwire: WorldTripwire
    ) -> None:
        with story_tripwire.paused():
            _, _, story = await _scene(db_session)
        await db_session.refresh(story, ["legacy_associations"])
        story.title = "Renamed without a note"
        with pytest.raises(WorldChangeNotNoted):
            await db_session.commit()
        story_tripwire.violations.clear()
        await db_session.rollback()

    async def test_unnoted_attachment_trips(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            author, _, story = await _scene(db_session)
            media = await _media(db_session, author)
            await db_session.commit()
        await db_session.refresh(story, ["legacy_associations"])
        db_session.add(
            StoryAttachment(
                story_id=story.id,
                media_id=media.id,
                role="source",
                position=0,
                added_by=author.id,
            )
        )
        with pytest.raises(WorldChangeNotNoted):
            await db_session.commit()
        media_tripwire.violations.clear()
        await db_session.rollback()


class TestAttachAuthorization:
    @pytest.mark.parametrize("role", ["creator", "admin"])
    async def test_legacy_creator_or_admin_is_not_the_author(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire, role: str
    ) -> None:
        with media_tripwire.paused():
            creator = await _user(db_session, "creator")
            legacy = await _legacy(db_session, "L", creator)
            author = await _user(db_session, "author")
            await _member(db_session, legacy, author, "advocate")
            story = await _story(db_session, author=author, legacy=legacy)
            if role == "creator":
                actor = creator
            else:
                actor = await _user(db_session, "admin")
                await _member(db_session, legacy, actor, "admin")
            theirs = await _media(db_session, actor)
            authors = await _media(db_session, author)
            await db_session.commit()
        for media in (theirs, authors):
            with pytest.raises(HTTPException) as exc:
                await svc.attach(
                    db_session, story, media, "source", None, None, actor.id
                )
            assert exc.value.status_code == 403
        assert await _rows(db_session, story) == []

    async def test_link_shared_reader_cannot_attach(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            author, legacy, story = await _scene(db_session)
            receiver_creator = await _user(db_session, "receiver")
            receiver = await _legacy(db_session, "Receiver", receiver_creator)
            db_session.add(
                LegacyLink(
                    person_id=receiver.person_id,
                    requester_legacy_id=receiver.id,
                    target_legacy_id=legacy.id,
                    requested_by=receiver_creator.id,
                    status="active",
                    target_share_mode="all",
                )
            )
            media = await _media(db_session, receiver_creator)
            await db_session.commit()
        # The link share lets them read the private story...
        await require_story_read_access(db_session, story.id, receiver_creator.id)
        # ...but never write to it.
        with pytest.raises(HTTPException) as exc:
            await svc.attach(
                db_session, story, media, "source", None, None, receiver_creator.id
            )
        assert exc.value.status_code == 403
        assert await _rows(db_session, story) == []

    async def test_pending_member(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            author, legacy, story = await _scene(db_session)
            draft = await _story(
                db_session, author=author, legacy=legacy, status="draft"
            )
            pending = await _user(db_session, "pending")
            await _member(db_session, legacy, pending, "pending")
            media = await _media(db_session, pending)
            await db_session.commit()
        for target, status in ((story, 403), (draft, 404)):
            with pytest.raises(HTTPException) as exc:
                await svc.attach(
                    db_session, target, media, "source", None, None, pending.id
                )
            assert exc.value.status_code == status
            assert await _rows(db_session, target) == []

    async def test_story_checks_come_before_media_checks(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        """A non-author learns nothing about the media: 403 or 404 before any 422."""
        with media_tripwire.paused():
            author, legacy, story = await _scene(db_session)
            draft = await _story(
                db_session, author=author, legacy=legacy, status="draft"
            )
            other = await _user(db_session, "other")
            await _member(db_session, legacy, other, "advocate")
            authors = await _media(db_session, author)
            own_pending = await _media(db_session, other, confirmed=False)
            await db_session.commit()
        for target, status in ((story, 403), (draft, 404)):
            for media in (authors, own_pending):
                with pytest.raises(HTTPException) as exc:
                    await svc.attach(
                        db_session, target, media, "cover", -1, {"page": 0}, other.id
                    )
                assert exc.value.status_code == status

    async def test_missing_story_404(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            author, _, _ = await _scene(db_session)
            media = await _media(db_session, author)
            await db_session.commit()
        ghost = Story(id=uuid4(), author_id=author.id, title="x", content="x")
        with pytest.raises(HTTPException) as exc:
            await svc.attach(db_session, ghost, media, "source", None, None, author.id)
        assert exc.value.status_code == 404

    async def test_author_attaches_to_own_draft_and_personal_story(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            author, legacy, _ = await _scene(db_session)
            draft = await _story(
                db_session, author=author, legacy=legacy, status="draft"
            )
            personal = await _story(
                db_session, author=author, legacy=legacy, visibility="personal"
            )
            media = await _media(db_session, author)
            await db_session.commit()
        for target in (draft, personal):
            await svc.attach(db_session, target, media, "source", None, None, author.id)
        await db_session.commit()
        assert len(await _rows(db_session, draft)) == 1
        assert len(await _rows(db_session, personal)) == 1

    async def test_added_by_is_owner_and_grants_story_readers_only(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            author, legacy, story = await _scene(db_session)
            reader = await _user(db_session, "reader")
            await _member(db_session, legacy, reader, "admirer")
            outsider = await _user(db_session, "outsider")
            media = await _media(db_session, author)
            await db_session.commit()
        assert not (await can_read_media(db_session, media, reader.id))[0]

        row = await svc.attach(
            db_session, story, media, "illustration", None, None, author.id
        )
        await db_session.commit()
        assert row.added_by == author.id == media.owner_id
        assert await can_read_media(db_session, media, reader.id) == (
            True,
            "story_reader",
        )
        assert not (await can_read_media(db_session, media, outsider.id))[0]

    async def test_never_creates_media_legacies_rows(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            author, first, story = await _scene(db_session)
            second = await _legacy(db_session, "Second", author)
            await _second_legacy(db_session, story, second)
            loose = await _media(db_session, author)
            in_first = await _media(db_session, author, galleries=(first,))
            await db_session.commit()

        await svc.attach(db_session, story, loose, "source", None, None, author.id)
        await svc.attach(
            db_session, story, in_first, "illustration", None, None, author.id
        )
        await db_session.commit()

        assert await _galleries(db_session, loose) == []
        assert [g.legacy_id for g in await _galleries(db_session, in_first)] == [
            first.id
        ]
        # Both of the story's legacies are noted (the tripwire also demands it).
        for legacy in (first, second):
            kinds = await _kinds(db_session, legacy)
            assert ("story.updated", "story") in kinds
            assert not [k for k in kinds if k[1] == "media"]


class TestDetachAuthorization:
    async def test_non_author_on_other_authors_draft_is_404(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            author, legacy, _ = await _scene(db_session)
            draft = await _story(
                db_session, author=author, legacy=legacy, status="draft"
            )
            other = await _user(db_session, "other")
            await _member(db_session, legacy, other, "admin")
            media = await _media(db_session, author)
            await db_session.commit()
        await svc.attach(db_session, draft, media, "source", None, None, author.id)
        await db_session.commit()
        with pytest.raises(HTTPException) as exc:
            await svc.detach(db_session, draft, media, other.id)
        assert exc.value.status_code == 404
        assert len(await _rows(db_session, draft)) == 1

    async def test_legacy_creator_cannot_detach(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            creator = await _user(db_session, "creator")
            legacy = await _legacy(db_session, "L", creator)
            author = await _user(db_session, "author")
            await _member(db_session, legacy, author, "advocate")
            story = await _story(db_session, author=author, legacy=legacy)
            media = await _media(db_session, author)
            await db_session.commit()
        await svc.attach(db_session, story, media, "source", None, None, author.id)
        await db_session.commit()
        with pytest.raises(HTTPException) as exc:
            await svc.detach(db_session, story, media, creator.id)
        assert exc.value.status_code == 403
        assert len(await _rows(db_session, story)) == 1

    async def test_detach_leaves_media_with_owner(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            author, legacy, story = await _scene(db_session)
            other_legacy = await _legacy(db_session, "Gallery", author)
            reader = await _user(db_session, "reader")
            await _member(db_session, legacy, reader, "admirer")
            loose = await _media(db_session, author)
            shown = await _media(db_session, author, galleries=(other_legacy,))
            await db_session.commit()
        for media in (loose, shown):
            await svc.attach(db_session, story, media, "source", None, None, author.id)
        await db_session.commit()
        assert (await can_read_media(db_session, loose, reader.id))[0]

        for media in (loose, shown):
            await svc.detach(db_session, story, media, author.id)
        await db_session.commit()

        for media in (loose, shown):
            await db_session.refresh(media)
            assert media.owner_id == author.id
            assert await can_read_media(db_session, media, author.id) == (
                True,
                "owner",
            )
        # The story no longer grants a read; the gallery row is untouched.
        assert not (await can_read_media(db_session, loose, reader.id))[0]
        assert await _galleries(db_session, loose) == []
        assert [g.legacy_id for g in await _galleries(db_session, shown)] == [
            other_legacy.id
        ]


class TestLoadStoryInLegacy:
    async def test_story_outside_the_legacy_is_404_even_for_author(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            author, legacy, story = await _scene(db_session)
            elsewhere = await _legacy(db_session, "Elsewhere", author)
            other = await _user(db_session, "other")
            await _member(db_session, elsewhere, other, "advocate")
            await db_session.commit()
        # The author, and a non-author who would otherwise get 403.
        for user in (author, other):
            with pytest.raises(HTTPException) as exc:
                await svc.load_story_in_legacy(
                    db_session, elsewhere.id, story.id, user.id
                )
            assert exc.value.status_code == 404
        loaded = await svc.load_story_in_legacy(
            db_session, legacy.id, story.id, author.id
        )
        assert loaded.id == story.id

    async def test_missing_story_is_404(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            author, legacy, _ = await _scene(db_session)
        with pytest.raises(HTTPException) as exc:
            await svc.load_story_in_legacy(db_session, legacy.id, uuid4(), author.id)
        assert exc.value.status_code == 404

    async def test_write_rule_applies_inside_the_legacy(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        with media_tripwire.paused():
            author, legacy, story = await _scene(db_session)
            draft = await _story(
                db_session, author=author, legacy=legacy, status="draft"
            )
            other = await _user(db_session, "other")
            await _member(db_session, legacy, other, "advocate")
            await db_session.commit()
        for target, status in ((story, 403), (draft, 404)):
            with pytest.raises(HTTPException) as exc:
                await svc.load_story_in_legacy(
                    db_session, legacy.id, target.id, other.id
                )
            assert exc.value.status_code == status
