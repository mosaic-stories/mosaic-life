"""Capture provenance and A's sharing policy (page-to-story design D9, task 9.5).

The draft step marks its story ``from_capture`` and its pages
``Media.from_capture`` in the draft transaction, for automated and "write it
myself" drafts. Capture intake marks pages with ``mark_capture_sources``. The
marks are never cleared, so after the sources are detached, the capture is
deleted or an old version is restored, the story still cannot be made public
and the files still cannot be placed publicly or in a gallery.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import BackgroundTasks, HTTPException
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.associations import MediaLegacy
from app.models.capture import STATUS_WAITING, Capture
from app.models.job import STATUS_WAITING as JOB_WAITING
from app.models.legacy import Legacy
from app.models.media import Media
from app.models.story import Story
from app.models.story_attachment import StoryAttachment
from app.models.user import User
from app.services import capture_rules
from app.services.capture import draft as draft_module
from app.services.capture.draft import draft_by_hand, make_draft
from app.services.capture.removal import delete_captures
from app.services.capture.tidy import page_tidy
from app.services.story_version import restore_version
from tests.conftest import create_auth_headers_for_user
from tests.services.test_capture_draft import PAGES, _capture
from tests.test_media_access import _legacy, _media, _story, _user
from tests.world_tripwire import WorldTripwire

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("media_tripwire", "story_tripwire"),
]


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


def _h(user: User) -> dict[str, str]:
    return create_auth_headers_for_user(user)


async def _scene(db: AsyncSession) -> tuple[User, Legacy]:
    author = await _user(db, "author")
    legacy = await _legacy(db, "Legacy", author)
    await db.commit()
    return author, legacy


async def _drafted(
    db: AsyncSession, author: User, legacy: Legacy
) -> tuple[Capture, Story, list[Media]]:
    capture, pages, _ = await _capture(db, author, legacy, PAGES)
    story = await make_draft(db, capture, tidy=page_tidy)
    return capture, story, pages


async def _detach_all(
    client: AsyncClient, legacy: Legacy, story: Story, pages: list[Media], user: User
) -> None:
    for page in pages:
        response = await client.delete(
            f"/api/world/v1/legacies/{legacy.id}/stories/{story.id}"
            f"/attachments/{page.id}",
            headers=_h(user),
        )
        assert response.status_code == 204, response.text


async def _attachments(db: AsyncSession, story: Story) -> int:
    return int(
        await db.scalar(
            select(func.count())
            .select_from(StoryAttachment)
            .where(StoryAttachment.story_id == story.id)
        )
        or 0
    )


async def _make_public(
    client: AsyncClient, db: AsyncSession, story: Story, user: User
) -> None:
    """A direct public write is refused and the audience is unchanged."""
    await db.refresh(story)
    before = story.visibility
    response = await client.put(
        f"/api/stories/{story.id}",
        json={"visibility": "public"},
        headers=_h(user),
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == capture_rules.CAPTURE_NOT_PUBLIC
    await db.refresh(story)
    assert story.visibility == before != "public"


class TestMarks:
    async def test_make_draft_marks_the_story_and_its_pages(
        self, db_session: AsyncSession
    ) -> None:
        author, legacy = await _scene(db_session)
        _, story, pages = await _drafted(db_session, author, legacy)

        await db_session.refresh(story)
        assert story.from_capture is True
        for page in pages:
            await db_session.refresh(page)
            assert page.from_capture is True

    async def test_draft_by_hand_marks_the_story_and_its_pages(
        self, db_session: AsyncSession
    ) -> None:
        author, legacy = await _scene(db_session)
        capture, pages, _ = await _capture(
            db_session,
            author,
            legacy,
            PAGES,
            status=STATUS_WAITING,
            job_status=JOB_WAITING,
        )

        story = await draft_by_hand(db_session, capture)

        await db_session.refresh(story)
        assert story.from_capture is True
        for page in pages:
            await db_session.refresh(page)
            assert page.from_capture is True

    async def test_mark_capture_sources_marks_only_the_given_media(
        self, db_session: AsyncSession, media_tripwire: WorldTripwire
    ) -> None:
        author, _ = await _scene(db_session)
        with media_tripwire.paused():
            first = await _media(db_session, author)
            second = await _media(db_session, author)
            other = await _media(db_session, author)
            await db_session.commit()

        await capture_rules.mark_capture_sources(db_session, [first.id, second.id])
        # Idempotent, and an empty list does nothing.
        await capture_rules.mark_capture_sources(db_session, [first.id])
        await capture_rules.mark_capture_sources(db_session, [])
        await db_session.commit()

        for item, marked in ((first, True), (second, True), (other, False)):
            await db_session.refresh(item)
            assert item.from_capture is marked
            assert await capture_rules.is_capture_source(db_session, item.id) is marked

    async def test_marks_leave_an_ordinary_story_alone(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        story_tripwire: WorldTripwire,
    ) -> None:
        author, legacy = await _scene(db_session)
        with story_tripwire.paused():
            story = await _story(db_session, author=author, legacy=legacy)
            await db_session.commit()
        assert story.from_capture is False

        response = await client.put(
            f"/api/stories/{story.id}",
            json={"visibility": "public"},
            headers=_h(author),
        )
        assert response.status_code == 200, response.text


class TestAfterDetachment:
    async def test_public_write_is_refused_after_the_sources_are_detached(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        author, legacy = await _scene(db_session)
        _, story, pages = await _drafted(db_session, author, legacy)
        await _detach_all(client, legacy, story, pages, author)
        assert await _attachments(db_session, story) == 0

        await _make_public(client, db_session, story, author)
        # Other choices stay open.
        response = await client.put(
            f"/api/stories/{story.id}",
            json={"visibility": "personal"},
            headers=_h(author),
        )
        assert response.status_code == 200, response.text

    async def test_public_write_is_refused_after_the_capture_is_deleted(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        author, legacy = await _scene(db_session)
        capture, story, pages = await _drafted(db_session, author, legacy)
        await _detach_all(client, legacy, story, pages, author)
        await delete_captures(db_session, Capture.id == capture.id)
        await db_session.commit()
        assert await db_session.get(Capture, capture.id) is None

        await _make_public(client, db_session, story, author)
        # Every visibility write path consults the same rule (Evolve accept).
        with pytest.raises(HTTPException) as exc:
            await capture_rules.ensure_story_visibility_allowed(
                db_session, story, "public", surface="evolution_accept"
            )
        assert exc.value.status_code == 422

    async def test_detached_source_is_not_placed_publicly(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        story_tripwire: WorldTripwire,
        media_tripwire: WorldTripwire,
    ) -> None:
        author, legacy = await _scene(db_session)
        capture, story, pages = await _drafted(db_session, author, legacy)
        await _detach_all(client, legacy, story, pages, author)
        await delete_captures(db_session, Capture.id == capture.id)
        await db_session.commit()
        page = pages[0]
        with story_tripwire.paused():
            public = await _story(
                db_session, author=author, legacy=legacy, visibility="public"
            )
            await db_session.commit()

        # Not on a public story, in any role.
        for role in ("source", "illustration"):
            response = await client.put(
                f"/api/world/v1/legacies/{legacy.id}/stories/{public.id}"
                f"/attachments/{page.id}",
                json={"role": role},
                headers=_h(author),
            )
            assert response.status_code == 422, role
            assert response.json()["detail"] == capture_rules.SOURCE_ON_PUBLIC_STORY
        assert await _attachments(db_session, public) == 0

        # Not in a gallery.
        response = await client.post(
            f"/api/media/{page.id}/legacy-associations",
            json={"legacy_id": str(legacy.id), "role": "primary"},
            headers=_h(author),
        )
        assert response.status_code == 422, response.text
        assert response.json()["detail"] == capture_rules.SOURCE_IN_GALLERY
        in_gallery = await db_session.scalar(
            select(func.count())
            .select_from(MediaLegacy)
            .where(MediaLegacy.media_id == page.id)
        )
        assert in_gallery == 0

        # Not as legacy artwork, even when it sits in the gallery.
        with media_tripwire.paused():
            db_session.add(
                MediaLegacy(
                    media_id=page.id, legacy_id=legacy.id, role="primary", position=0
                )
            )
            await db_session.commit()
        for kind in ("profile-image", "background-image"):
            response = await client.patch(
                f"/api/legacies/{legacy.id}/{kind}",
                json={"media_id": str(page.id)},
                headers=_h(author),
            )
            assert response.status_code == 422, kind
            assert response.json()["detail"] == capture_rules.SOURCE_AS_ARTWORK
        await db_session.refresh(legacy)
        assert legacy.profile_image_id is None
        assert legacy.background_image_id is None

    async def test_a_story_carrying_a_capture_file_as_illustration_stays_private(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        story_tripwire: WorldTripwire,
    ) -> None:
        author, legacy = await _scene(db_session)
        _, story, pages = await _drafted(db_session, author, legacy)
        await _detach_all(client, legacy, story, pages, author)
        with story_tripwire.paused():
            other = await _story(db_session, author=author, legacy=legacy)
            await db_session.commit()
        url = (
            f"/api/world/v1/legacies/{legacy.id}/stories/{other.id}"
            f"/attachments/{pages[0].id}"
        )
        attached = await client.put(
            url, json={"role": "illustration"}, headers=_h(author)
        )
        assert attached.status_code == 200, attached.text

        await _make_public(client, db_session, other, author)

        # Once the capture file is gone from it, it is an ordinary story.
        detached = await client.delete(url, headers=_h(author))
        assert detached.status_code == 204
        response = await client.put(
            f"/api/stories/{other.id}",
            json={"visibility": "public"},
            headers=_h(author),
        )
        assert response.status_code == 200, response.text


class TestVersionRestore:
    async def test_restoring_an_old_version_keeps_the_story_private(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        author, legacy = await _scene(db_session)
        capture, story, pages = await _drafted(db_session, author, legacy)
        response = await client.put(
            f"/api/stories/{story.id}",
            json={"content": "Rewritten by the author."},
            headers=_h(author),
        )
        assert response.status_code == 200, response.text
        await _detach_all(client, legacy, story, pages, author)
        await delete_captures(db_session, Capture.id == capture.id)
        await db_session.commit()

        await restore_version(db_session, story.id, 1, author.id, BackgroundTasks())
        await db_session.commit()

        await db_session.refresh(story)
        assert story.content == "Dear Ruth, the war is over.\n\nYour loving father"
        assert story.visibility == "private"
        assert story.from_capture is True
        await _make_public(client, db_session, story, author)
