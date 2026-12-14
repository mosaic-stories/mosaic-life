"""Photo questions over real views (photo-intake D8, task 8.3).

``photo_untold`` reads only the caller's view: gallery photos the caller may
read and attachments on stories the caller may read. These tests seed rows
directly and run the questions read, so the rule sees exactly what
``compute_world_view`` returns.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.legacy import Legacy
from app.models.media import Media
from app.models.user import User
from app.schemas.world import WorldQuestion
from app.services.questions.read import QuestionsRead, read_questions
from tests.test_media_access import (
    _access,
    _attach,
    _legacy,
    _media,
    _member,
    _story,
    _user,
)

pytestmark = pytest.mark.asyncio

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
ALL_ANSWERS = ["story", "conversation", "recording"]


@dataclass
class Scene:
    legacy: Legacy
    uploader: User  # creator; owns the gallery photos
    reader: User  # advocate; did not upload anything
    author: User  # advocate; writes stories
    other: User  # advocate; writes `personal` stories
    admirer: User


async def _scene(db: AsyncSession) -> Scene:
    uploader = await _user(db, "uploader")
    legacy = await _legacy(db, "Photo Question Legacy", uploader)
    reader = await _user(db, "reader")
    author = await _user(db, "author")
    other = await _user(db, "other")
    admirer = await _user(db, "admirer")
    for member in (reader, author, other):
        await _member(db, legacy, member, "advocate")
    await _member(db, legacy, admirer, "admirer")
    await db.commit()
    return Scene(legacy, uploader, reader, author, other, admirer)


async def _gallery_photo(
    db: AsyncSession,
    scene: Scene,
    *,
    owner: User | None = None,
    created_at: datetime | None = None,
    prepared: bool = True,
) -> Media:
    media = await _media(db, owner or scene.uploader, galleries=(scene.legacy,))
    if created_at is not None:
        media.created_at = created_at
    if not prepared:
        media.prepared_at = None
    await db.commit()
    return media


async def _read(db: AsyncSession, scene: Scene, user: User, role: str) -> QuestionsRead:
    return await read_questions(
        db, _access(user, scene.legacy, role), limit=20, now=NOW
    )


def _photo_questions(result: QuestionsRead) -> list[WorldQuestion]:
    return [
        q
        for q in result.body.questions
        if q.gap is not None and q.gap.rule == "photo_untold"
    ]


def _photo_ids(result: QuestionsRead) -> list[object]:
    return [q.gap.media_id for q in _photo_questions(result) if q.gap is not None]


class TestPhotoUntold:
    async def test_gallery_photo_fires_for_an_advocate_who_did_not_upload_it(
        self, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        photo = await _gallery_photo(db_session, scene)

        result = await _read(db_session, scene, scene.reader, "advocate")

        [question] = _photo_questions(result)
        assert question.kind == "gap" and question.lens == "house"
        assert question.gap is not None
        assert question.gap.media_id == photo.id
        assert question.gap.node_id is None
        assert question.gap.reason == "No one has told this photo's story yet"
        assert question.answer_with == ["story", "recording"]
        # Every other question keeps all three answer types.
        others = [q for q in result.body.questions if q is not question]
        assert others and all(q.answer_with == ALL_ANSWERS for q in others)
        assert all(q.gap is None or q.gap.media_id is None for q in others)

        # The uploader is asked too.
        own = await _read(db_session, scene, scene.uploader, "creator")
        assert _photo_ids(own) == [photo.id]

    @pytest.mark.parametrize("attacher", ["uploader", "author"])
    async def test_photo_on_a_readable_published_story_does_not_fire(
        self, db_session: AsyncSession, attacher: str
    ) -> None:
        scene = await _scene(db_session)
        photo = await _gallery_photo(db_session, scene)
        before = await _read(db_session, scene, scene.reader, "advocate")
        assert _photo_ids(before) == [photo.id]

        writer: User = getattr(scene, attacher)
        story = await _story(db_session, author=writer, legacy=scene.legacy)
        await _attach(db_session, story, photo, added_by=writer)
        await db_session.commit()

        for user, role in (
            (scene.reader, "advocate"),
            (scene.uploader, "creator"),
            (scene.author, "advocate"),
        ):
            after = await _read(db_session, scene, user, role)
            assert _photo_ids(after) == [], (attacher, role)

    async def test_photo_only_on_another_members_personal_story_still_fires(
        self, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        photo = await _gallery_photo(db_session, scene)
        before = await _read(db_session, scene, scene.reader, "advocate")

        personal = await _story(
            db_session, author=scene.other, legacy=scene.legacy, visibility="personal"
        )
        await _attach(db_session, personal, photo, added_by=scene.other)
        await db_session.commit()
        after = await _read(db_session, scene, scene.reader, "advocate")

        assert _photo_ids(after) == [photo.id]
        assert after.body.model_dump() == before.body.model_dump()
        assert after.digest == before.digest
        # The personal story's author can read it, so it is told for them.
        theirs = await _read(db_session, scene, scene.other, "advocate")
        assert _photo_ids(theirs) == []

    async def test_photo_visible_only_through_an_unreadable_story_is_absent(
        self, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        # Not in any gallery; only on another member's personal story.
        hidden = await _media(db_session, scene.other)
        personal = await _story(
            db_session, author=scene.other, legacy=scene.legacy, visibility="personal"
        )
        await _attach(db_session, personal, hidden, added_by=scene.other)
        await db_session.commit()

        result = await _read(db_session, scene, scene.reader, "advocate")

        assert _photo_ids(result) == []
        assert str(hidden.id) not in str(result.body.model_dump())

    async def test_held_back_photo_fires_for_no_one(
        self, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        held = await _gallery_photo(
            db_session, scene, owner=scene.author, prepared=False
        )

        for user, role in (
            (scene.author, "advocate"),  # the uploader: `preparing`
            (scene.reader, "advocate"),  # others: not readable yet
            (scene.uploader, "creator"),
        ):
            result = await _read(db_session, scene, user, role)
            assert _photo_ids(result) == [], role
            assert str(held.id) not in str(result.body.model_dump()), role

    async def test_keys_match_across_members_and_hide_the_media_id(
        self, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        photo = await _gallery_photo(db_session, scene)

        ids = set()
        for user, role in (
            (scene.reader, "advocate"),
            (scene.author, "advocate"),
            (scene.uploader, "creator"),
        ):
            [question] = _photo_questions(await _read(db_session, scene, user, role))
            ids.add(question.id)
        [key] = ids
        assert str(photo.id) not in key
        assert photo.id.hex not in key
        assert photo.id.hex[:8] not in key

    async def test_newest_photo_first(self, db_session: AsyncSession) -> None:
        scene = await _scene(db_session)
        last_month = await _gallery_photo(
            db_session, scene, created_at=NOW - timedelta(days=30)
        )
        today = await _gallery_photo(db_session, scene, created_at=NOW)

        result = await _read(db_session, scene, scene.reader, "advocate")

        assert _photo_ids(result) == [today.id, last_month.id]

    async def test_admirer_gets_an_empty_list(self, db_session: AsyncSession) -> None:
        scene = await _scene(db_session)
        await _gallery_photo(db_session, scene)

        result = await _read(db_session, scene, scene.admirer, "admirer")

        assert result.body.questions == []
        assert result.body.has_more is False
