"""``listDerivedTexts`` (page-to-story task 9.2; ``derived-text`` spec).

Whoever can read a source can read its derived text; every refusal answers
exactly as a media id that does not exist.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.derived_text import (
    KIND_DESCRIPTION,
    KIND_TRANSCRIPTION,
    DerivedText,
)
from app.models.legacy import Legacy
from app.models.media import Media
from app.models.story import Story
from app.models.story_attachment import ROLE_SOURCE, StoryAttachment
from app.models.user import User
from app.models.world import WorldChange
from tests.conftest import create_auth_headers_for_user
from tests.test_media_access import _legacy, _media, _member, _story, _user

pytestmark = pytest.mark.asyncio


@dataclass
class Scene:
    legacy: Legacy
    uploader: User  # advocate whose page it is
    other: User  # advocate, another author
    admirer: User
    outsider: User  # no membership


async def _scene(db: AsyncSession) -> Scene:
    creator = await _user(db, "creator")
    legacy = await _legacy(db, "Derived Text Legacy", creator)
    scene = Scene(
        legacy=legacy,
        uploader=await _user(db, "uploader"),
        other=await _user(db, "other"),
        admirer=await _user(db, "admirer"),
        outsider=await _user(db, "outsider"),
    )
    await _member(db, legacy, scene.uploader, "advocate")
    await _member(db, legacy, scene.other, "advocate")
    await _member(db, legacy, scene.admirer, "admirer")
    return scene


async def _page(db: AsyncSession, scene: Scene, *, origin: bool = True) -> Media:
    """A private confirmed page outside every gallery, as a capture uploads it."""
    page = await _media(db, scene.uploader)
    if origin:
        page.upload_legacy_id = scene.legacy.id
    await db.flush()
    return page


async def _source_of(
    db: AsyncSession, scene: Scene, page: Media, *, status: str
) -> Story:
    story = await _story(db, author=scene.uploader, legacy=scene.legacy, status=status)
    db.add(
        StoryAttachment(
            story_id=story.id,
            media_id=page.id,
            role=ROLE_SOURCE,
            position=0,
            added_by=scene.uploader.id,
        )
    )
    await db.flush()
    return story


def _derived(
    page: Media,
    *,
    kind: str = KIND_TRANSCRIPTION,
    text: str = "Dear Anna, the harvest was late this year.",
    requested_by: User | None = None,
    created_at: datetime | None = None,
) -> DerivedText:
    return DerivedText(
        media_id=page.id,
        kind=kind,
        language="en",
        provider="bedrock",
        model="page-reader-model",
        requested_by_user_id=requested_by.id if requested_by else None,
        text=text,
        created_at=created_at or datetime.now(UTC),
    )


def _url(legacy: Legacy | UUID, media_id: UUID) -> str:
    lid = legacy.id if isinstance(legacy, Legacy) else legacy
    return f"/api/world/v1/legacies/{lid}/media/{media_id}/derived-texts"


async def _get(
    client: AsyncClient, user: User, legacy: Legacy | UUID, media_id: UUID
) -> Response:
    return await client.get(
        _url(legacy, media_id), headers=create_auth_headers_for_user(user)
    )


async def _missing(client: AsyncClient, user: User, legacy: Legacy) -> Response:
    response = await _get(client, user, legacy, uuid4())
    assert response.status_code == 404
    return response


def _assert_same_refusal(refused: Response, missing: Response) -> None:
    assert refused.status_code == 404
    assert refused.status_code == missing.status_code
    assert refused.json() == missing.json()
    assert refused.headers["content-type"] == missing.headers["content-type"]


async def _changes(db: AsyncSession) -> int:
    return int(await db.scalar(select(func.count()).select_from(WorldChange)) or 0)


class TestReaders:
    async def test_uploader_reads_their_page_attached_to_their_draft(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        page = await _page(db_session, scene)
        await _source_of(db_session, scene, page, status="draft")
        row = _derived(page, requested_by=scene.uploader)
        db_session.add(row)
        await db_session.commit()
        before = await _changes(db_session)

        response = await _get(client, scene.uploader, scene.legacy, page.id)

        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "private, no-store"
        body = response.json()
        assert len(body) == 1
        item = body[0]
        assert set(item) == {
            "id",
            "kind",
            "language",
            "text",
            "segments",
            "model",
            "requested_by_user_id",
            "created_at",
        }
        assert item["id"] == str(row.id)
        assert item["kind"] == "transcription"
        assert item["language"] == "en"
        assert item["text"] == row.text
        assert item["segments"] is None
        assert item["model"] == "page-reader-model"
        assert item["requested_by_user_id"] == str(scene.uploader.id)
        # A read: nothing is noted in the change log.
        assert await _changes(db_session) == before

    async def test_uploader_reads_an_unattached_page_uploaded_here(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        page = await _page(db_session, scene)
        db_session.add(_derived(page, requested_by=scene.uploader))
        await db_session.commit()

        response = await _get(client, scene.uploader, scene.legacy, page.id)

        assert response.status_code == 200, response.text
        assert [d["kind"] for d in response.json()] == ["transcription"]

    @pytest.mark.parametrize("role", ["other", "admirer"])
    async def test_reader_of_a_published_story_reads_its_source_page(
        self, client: AsyncClient, db_session: AsyncSession, role: str
    ) -> None:
        scene = await _scene(db_session)
        page = await _page(db_session, scene)
        await _source_of(db_session, scene, page, status="published")
        db_session.add(_derived(page, requested_by=scene.uploader))
        await db_session.commit()
        reader = scene.other if role == "other" else scene.admirer

        response = await _get(client, reader, scene.legacy, page.id)

        assert response.status_code == 200, response.text
        [item] = response.json()
        assert item["text"] == "Dear Anna, the harvest was late this year."
        # The spec names the requester to every reader; nothing hides it.
        assert item["requested_by_user_id"] == str(scene.uploader.id)

    async def test_gallery_member_reads_a_gallery_page(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        page = await _media(db_session, scene.uploader, galleries=(scene.legacy,))
        db_session.add(_derived(page))
        await db_session.commit()

        response = await _get(client, scene.admirer, scene.legacy, page.id)

        assert response.status_code == 200, response.text
        [item] = response.json()
        assert item["requested_by_user_id"] is None

    async def test_page_without_derived_text_answers_an_empty_list(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        page = await _page(db_session, scene)
        await _source_of(db_session, scene, page, status="published")
        await db_session.commit()

        for user in (scene.uploader, scene.other):
            response = await _get(client, user, scene.legacy, page.id)
            assert response.status_code == 200, response.text
            assert response.json() == []

    async def test_oldest_first(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        page = await _page(db_session, scene)
        await _source_of(db_session, scene, page, status="published")
        now = datetime.now(UTC)
        newer = _derived(page, kind=KIND_DESCRIPTION, text="A letter.", created_at=now)
        older = _derived(page, created_at=now - timedelta(minutes=5))
        db_session.add_all([newer, older])
        await db_session.commit()

        response = await _get(client, scene.other, scene.legacy, page.id)

        assert response.status_code == 200, response.text
        assert [d["id"] for d in response.json()] == [str(older.id), str(newer.id)]
        assert [d["kind"] for d in response.json()] == ["transcription", "description"]


class TestRefusals:
    async def test_page_attached_only_to_another_members_draft(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        page = await _page(db_session, scene)
        await _source_of(db_session, scene, page, status="draft")
        db_session.add(_derived(page, requested_by=scene.uploader))
        await db_session.commit()

        missing = await _missing(client, scene.other, scene.legacy)
        for user in (scene.other, scene.admirer):
            refused = await _get(client, user, scene.legacy, page.id)
            _assert_same_refusal(refused, missing)
            assert "Dear Anna" not in refused.text

    async def test_unattached_capture_page_is_refused_to_other_members(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        page = await _page(db_session, scene)
        db_session.add(_derived(page, requested_by=scene.uploader))
        await db_session.commit()

        missing = await _missing(client, scene.other, scene.legacy)
        refused = await _get(client, scene.other, scene.legacy, page.id)
        _assert_same_refusal(refused, missing)

    async def test_page_without_derived_text_refused_alike(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        """A refusal does not tell whether derived text exists."""
        scene = await _scene(db_session)
        with_text = await _page(db_session, scene)
        without_text = await _page(db_session, scene)
        for page in (with_text, without_text):
            await _source_of(db_session, scene, page, status="draft")
        db_session.add(_derived(with_text))
        await db_session.commit()

        a = await _get(client, scene.other, scene.legacy, with_text.id)
        b = await _get(client, scene.other, scene.legacy, without_text.id)
        _assert_same_refusal(a, b)

    async def test_unconfirmed_page_is_refused_to_others(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        page = await _media(
            db_session, scene.uploader, galleries=(scene.legacy,), confirmed=False
        )
        db_session.add(_derived(page))
        await db_session.commit()

        missing = await _missing(client, scene.other, scene.legacy)
        refused = await _get(client, scene.other, scene.legacy, page.id)
        _assert_same_refusal(refused, missing)

    async def test_readable_page_outside_this_legacy(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        """A page readable elsewhere is not served through a legacy it is not in."""
        scene = await _scene(db_session)
        elsewhere = await _legacy(db_session, "Elsewhere", scene.uploader)
        await _member(db_session, elsewhere, scene.other, "advocate")
        page = await _media(db_session, scene.uploader, galleries=(elsewhere,))
        page.upload_legacy_id = elsewhere.id
        db_session.add(_derived(page))
        await db_session.commit()

        # Readable through its own legacy ...
        ok = await _get(client, scene.other, elsewhere, page.id)
        assert ok.status_code == 200, ok.text
        # ... but not through this one, for a reader or for the uploader.
        for user in (scene.other, scene.uploader):
            missing = await _missing(client, user, scene.legacy)
            refused = await _get(client, user, scene.legacy, page.id)
            _assert_same_refusal(refused, missing)

    async def test_non_member_is_refused_by_world_access(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        """The shared World refusal (403), the same for real and missing media."""
        scene = await _scene(db_session)
        page = await _media(db_session, scene.uploader, galleries=(scene.legacy,))
        db_session.add(_derived(page))
        await db_session.commit()

        real = await _get(client, scene.outsider, scene.legacy, page.id)
        missing = await _get(client, scene.outsider, scene.legacy, uuid4())

        assert real.status_code == 403
        assert missing.status_code == real.status_code
        assert missing.json() == real.json()
        assert "Dear Anna" not in real.text

    async def test_requires_a_session(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        await db_session.commit()

        response = await client.get(_url(scene.legacy, uuid4()))

        assert response.status_code == 401
