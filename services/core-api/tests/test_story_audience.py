"""Capture placement and the audience preview (story-attachments task 10.3).

Owner decision 2026-12-05 (design D1): a captured story is never made public,
a capture source is never placed publicly, and before sharing the author sees
every effective legacy audience (link grants included), the whole files and
any existing gallery audience. A captured story's sharing write may carry the
previewed ``audience_version``; when the audience moved meanwhile it answers
409 with the refreshed preview.

Today a story is captured when it has a ``source`` attachment
(``capture_rules.is_captured_story``). Every refusal answers 422, keeps the
prior audience and notes nothing in the change log.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from fastapi import BackgroundTasks, HTTPException
from httpx import AsyncClient, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.associations import MediaLegacy
from app.models.legacy import Legacy
from app.models.legacy_link import LegacyLink, LegacyLinkShare
from app.models.media import Media
from app.models.story import Story
from app.models.story_attachment import StoryAttachment
from app.models.user import User
from app.models.world import WorldChange
from app.schemas.world import (
    WorldAudienceFile,
    WorldAudienceGalleryLegacy,
    WorldAudienceLegacy,
)
from app.services import capture_rules, story_evolution
from app.services.media_access import can_read_media
from app.services.story_access import can_read_story
from app.services.story_audience import audience_digest
from tests.conftest import create_auth_headers_for_user
from tests.test_media_access import _legacy, _media, _member, _story, _user
from tests.test_story_boundary_world_changes import _story_with_session
from tests.world_tripwire import WorldTripwire

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("media_tripwire", "story_tripwire"),
]

_WIRE: list[WorldTripwire] = []


@pytest.fixture(autouse=True)
def _wire(media_tripwire: WorldTripwire) -> None:
    _WIRE[:] = [media_tripwire]


@contextmanager
def _seed() -> Iterator[None]:
    """Seed rows directly; the writes under test run with the wire armed."""
    with _WIRE[0].paused():
        yield


@dataclass
class Scene:
    karen: Legacy  # the author's legacy
    pat: Legacy  # another legacy, reachable only through a link
    author: User  # creator of `karen`
    member: User  # advocate of `karen`
    pat_member: User  # advocate of `pat`


async def _scene(db: AsyncSession) -> Scene:
    with _seed():
        author = await _user(db, "author")
        karen = await _legacy(db, "Karen", author)
        member = await _user(db, "member")
        await _member(db, karen, member, "advocate")
        pat_creator = await _user(db, "patcreator")
        pat = await _legacy(db, "Pat", pat_creator)
        pat_member = await _user(db, "patmember")
        await _member(db, pat, pat_member, "advocate")
        await db.commit()
    return Scene(karen, pat, author, member, pat_member)


async def _attach(
    db: AsyncSession, story: Story, media: Media, role: str = "source"
) -> None:
    db.add(
        StoryAttachment(
            story_id=story.id,
            media_id=media.id,
            role=role,
            position=0,
            added_by=media.owner_id,
        )
    )
    await db.flush()


async def _captured(
    db: AsyncSession,
    scene: Scene,
    *,
    visibility: str = "private",
    status: str = "published",
) -> tuple[Story, Media]:
    with _seed():
        story = await _story(
            db,
            author=scene.author,
            legacy=scene.karen,
            visibility=visibility,
            status=status,
        )
        media = await _media(db, scene.author)
        await _attach(db, story, media)
        await db.commit()
    return story, media


async def _link(
    db: AsyncSession,
    scene: Scene,
    *,
    share_mode: str = "all",
    story: Story | None = None,
) -> LegacyLink:
    """An active link between Karen and Pat; Karen's side shares as given."""
    with _seed():
        link = LegacyLink(
            person_id=scene.karen.person_id,
            requester_legacy_id=scene.pat.id,
            target_legacy_id=scene.karen.id,
            requested_by=scene.pat_member.id,
            status="active",
            target_share_mode=share_mode,
        )
        db.add(link)
        await db.flush()
        if story is not None:
            db.add(
                LegacyLinkShare(
                    legacy_link_id=link.id,
                    source_legacy_id=scene.karen.id,
                    resource_type="story",
                    resource_id=story.id,
                    shared_by=scene.author.id,
                )
            )
        await db.commit()
    return link


def _h(user: User) -> dict[str, str]:
    return create_auth_headers_for_user(user)


def _audience_url(legacy: Legacy, story: Story | UUID) -> str:
    sid = story.id if isinstance(story, Story) else story
    return f"/api/world/v1/legacies/{legacy.id}/stories/{sid}/audience"


async def _preview(
    client: AsyncClient,
    user: User,
    legacy: Legacy,
    story: Story,
    **params: Any,
) -> Response:
    return await client.get(
        _audience_url(legacy, story), params=params, headers=_h(user)
    )


async def _changes(db: AsyncSession) -> int:
    return int(await db.scalar(select(func.count()).select_from(WorldChange)) or 0)


async def _visibility(db: AsyncSession, story: Story) -> str:
    await db.refresh(story)
    return story.visibility


def _named(body: dict[str, Any]) -> dict[str, tuple[str, str]]:
    return {a["legacy_id"]: (a["legacy_name"], a["via"]) for a in body["audiences"]}


# ---------------------------------------------------------------------------
# Public placement, through each entry point
# ---------------------------------------------------------------------------


class TestPublicPlacement:
    async def test_update_refuses_public_for_a_captured_story(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        story, _media_row = await _captured(db_session, scene)
        before = await _changes(db_session)

        response = await client.put(
            f"/api/stories/{story.id}",
            json={"visibility": "public", "title": "Renamed"},
            headers=_h(scene.author),
        )

        assert response.status_code == 422
        assert response.json()["detail"] == capture_rules.CAPTURE_NOT_PUBLIC
        assert await _visibility(db_session, story) == "private"
        assert story.title != "Renamed"
        assert await _changes(db_session) == before

    async def test_a_captured_story_keeps_its_other_choices(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        story, _media_row = await _captured(db_session, scene)
        response = await client.put(
            f"/api/stories/{story.id}",
            json={"visibility": "personal"},
            headers=_h(scene.author),
        )
        assert response.status_code == 200, response.text
        assert await _visibility(db_session, story) == "personal"

    async def test_an_ordinary_story_still_goes_public(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        with _seed():
            story = await _story(db_session, author=scene.author, legacy=scene.karen)
            illustration = await _media(db_session, scene.author)
            await _attach(db_session, story, illustration, role="illustration")
            await db_session.commit()

        response = await client.put(
            f"/api/stories/{story.id}",
            json={"visibility": "public"},
            headers=_h(scene.author),
        )
        assert response.status_code == 200, response.text
        assert await _visibility(db_session, story) == "public"

    async def test_create_refuses_public_for_a_capture(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Nothing is attached at creation, so today only C's provenance can
        make a new story a capture; the create path consults the same rule."""
        scene = await _scene(db_session)
        monkeypatch.setattr(
            capture_rules, "is_captured_story", AsyncMock(return_value=True)
        )
        body = {
            "content": "From a letter.",
            "visibility": "public",
            "legacies": [{"legacy_id": str(scene.karen.id), "role": "primary"}],
        }
        response = await client.post(
            "/api/stories/", json=body, headers=_h(scene.author)
        )

        assert response.status_code == 422
        assert response.json()["detail"] == capture_rules.CAPTURE_NOT_PUBLIC
        count = await db_session.scalar(
            select(func.count())
            .select_from(Story)
            .where(Story.author_id == scene.author.id)
        )
        assert count == 0
        assert await _changes(db_session) == 0

    async def test_create_public_ordinary_story(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        body = {
            "content": "An ordinary story.",
            "visibility": "public",
            "legacies": [{"legacy_id": str(scene.karen.id), "role": "primary"}],
        }
        response = await client.post(
            "/api/stories/", json=body, headers=_h(scene.author)
        )
        assert response.status_code == 201, response.text
        assert response.json()["visibility"] == "public"

    async def test_evolution_accept_refuses_public_for_a_captured_story(
        self, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        with _seed():
            story, session = await _story_with_session(
                db_session, scene.author, scene.karen, status="draft", draft=True
            )
            media = await _media(db_session, scene.author)
            await _attach(db_session, story, media)
            await db_session.commit()
        before = await _changes(db_session)

        with pytest.raises(HTTPException) as exc:
            await story_evolution.accept_session(
                db_session,
                session.id,
                story.id,
                scene.author.id,
                BackgroundTasks(),
                visibility="public",
            )

        assert exc.value.status_code == 422
        await db_session.rollback()
        await db_session.refresh(story)
        assert (story.visibility, story.status) == ("private", "draft")
        assert await _changes(db_session) == before

    async def test_attach_source_to_public_story_refused(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        with _seed():
            story = await _story(
                db_session, author=scene.author, legacy=scene.karen, visibility="public"
            )
            media = await _media(db_session, scene.author)
            await db_session.commit()
        before = await _changes(db_session)
        url = (
            f"/api/world/v1/legacies/{scene.karen.id}/stories/{story.id}"
            f"/attachments/{media.id}"
        )

        refused = await client.put(
            url, json={"role": "source"}, headers=_h(scene.author)
        )
        assert refused.status_code == 422
        assert refused.json()["detail"] == capture_rules.SOURCE_ON_PUBLIC_STORY
        assert await _changes(db_session) == before
        assert await db_session.get(StoryAttachment, (story.id, media.id)) is None

        # An illustration is still welcome, but it cannot become the source.
        ok = await client.put(
            url, json={"role": "illustration"}, headers=_h(scene.author)
        )
        assert ok.status_code == 200, ok.text
        rerole = await client.put(
            url, json={"role": "source"}, headers=_h(scene.author)
        )
        assert rerole.status_code == 422
        row = await db_session.get(StoryAttachment, (story.id, media.id))
        assert row is not None
        await db_session.refresh(row)
        assert row.role == "illustration"
        assert await _visibility(db_session, story) == "public"

    async def test_source_never_becomes_legacy_artwork(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        with _seed():
            story = await _story(db_session, author=scene.author, legacy=scene.karen)
            source = await _media(db_session, scene.author, galleries=(scene.karen,))
            await _attach(db_session, story, source)
            await db_session.commit()

        for kind in ("profile-image", "background-image"):
            response = await client.patch(
                f"/api/legacies/{scene.karen.id}/{kind}",
                json={"media_id": str(source.id)},
                headers=_h(scene.author),
            )
            assert response.status_code == 422, kind
            assert response.json()["detail"] == capture_rules.SOURCE_AS_ARTWORK
        await db_session.refresh(scene.karen)
        assert scene.karen.profile_image_id is None
        assert scene.karen.background_image_id is None

    async def test_legacy_artwork_cannot_be_attached_as_source(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        with _seed():
            story = await _story(db_session, author=scene.author, legacy=scene.karen)
            artwork = await _media(db_session, scene.author, galleries=(scene.karen,))
            scene.karen.profile_image_id = artwork.id
            await db_session.commit()

        response = await client.put(
            f"/api/world/v1/legacies/{scene.karen.id}/stories/{story.id}"
            f"/attachments/{artwork.id}",
            json={"role": "source"},
            headers=_h(scene.author),
        )
        assert response.status_code == 422
        assert response.json()["detail"] == capture_rules.ARTWORK_AS_SOURCE


# ---------------------------------------------------------------------------
# The preview
# ---------------------------------------------------------------------------


class TestPreview:
    async def test_private_draft_is_only_you(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        story, media = await _captured(
            db_session, scene, visibility="personal", status="draft"
        )
        response = await _preview(client, scene.author, scene.karen, story)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "private, no-store"
        body = response.json()
        assert body["only_you"] is True
        assert body["draft"] is True
        assert body["captured"] is True
        assert body["public"] is False
        assert body["audiences"] == []
        assert body["derived_text"] == []
        assert [f["media_id"] for f in body["files"]] == [str(media.id)]
        assert body["files"][0]["role"] == "source"
        assert body["files"][0]["in_gallery"] is False
        assert body["files"][0]["filename"] == "photo.jpg"

    async def test_linked_legacy_is_named(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        """A family shares with Karen's legacy; a link also grants Pat's."""
        scene = await _scene(db_session)
        story, media = await _captured(db_session, scene, visibility="personal")
        await _link(db_session, scene)

        body = (
            await _preview(
                client,
                scene.author,
                scene.karen,
                story,
                visibility="private",
                legacy_ids=[str(scene.karen.id)],
            )
        ).json()

        assert _named(body) == {
            str(scene.karen.id): ("Karen", "story_legacy"),
            str(scene.pat.id): ("Pat", "link"),
        }
        pat = next(a for a in body["audiences"] if a["via"] == "link")
        assert pat["via_legacy_id"] == str(scene.karen.id)
        assert pat["member_count"] == 2
        assert body["only_you"] is False
        assert body["visibility"] == "private"

        # The preview matches the read rule once it is shared.
        with _seed():
            story.visibility = "private"
            await db_session.commit()
        for user in (scene.member, scene.pat_member):
            assert (await can_read_story(db_session, story, user.id))[0]
            assert (await can_read_media(db_session, media, user.id))[0]

    async def test_selective_link_counts_only_when_this_story_is_shared(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        story, _media_row = await _captured(db_session, scene)
        link = await _link(db_session, scene, share_mode="selective")
        assert set(
            _named((await _preview(client, scene.author, scene.karen, story)).json())
        ) == {str(scene.karen.id)}
        with _seed():
            db_session.add(
                LegacyLinkShare(
                    legacy_link_id=link.id,
                    source_legacy_id=scene.karen.id,
                    resource_type="story",
                    resource_id=story.id,
                    shared_by=scene.author.id,
                )
            )
            await db_session.commit()
        body = (await _preview(client, scene.author, scene.karen, story)).json()
        assert set(_named(body)) == {str(scene.karen.id), str(scene.pat.id)}
        assert (await can_read_story(db_session, story, scene.pat_member.id))[0]

    async def test_public_ordinary_story(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        with _seed():
            story = await _story(
                db_session, author=scene.author, legacy=scene.karen, visibility="public"
            )
            await db_session.commit()
        body = (await _preview(client, scene.author, scene.karen, story)).json()
        assert (body["public"], body["only_you"], body["captured"]) == (
            True,
            False,
            False,
        )

    async def test_gallery_photo_on_a_private_story(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        """Attaching changes neither the gallery audience nor the story's."""
        scene = await _scene(db_session)
        with _seed():
            garden = await _legacy(db_session, "Garden", scene.author)
            gardener = await _user(db_session, "gardener")  # gallery only
            await _member(db_session, garden, gardener, "admirer")
            photo = await _media(db_session, scene.author, galleries=(garden,))
            story = await _story(db_session, author=scene.author, legacy=scene.karen)
            await db_session.commit()

        before = (await _preview(client, scene.author, scene.karen, story)).json()
        assert (await can_read_media(db_session, photo, gardener.id)) == (
            True,
            "gallery_member",
        )
        assert not (await can_read_media(db_session, photo, scene.member.id))[0]

        attached = await client.put(
            f"/api/world/v1/legacies/{scene.karen.id}/stories/{story.id}"
            f"/attachments/{photo.id}",
            json={"role": "illustration"},
            headers=_h(scene.author),
        )
        assert attached.status_code == 200, attached.text

        after = (await _preview(client, scene.author, scene.karen, story)).json()
        assert after["audiences"] == before["audiences"]
        assert [a["legacy_id"] for a in after["audiences"]] == [str(scene.karen.id)]
        (file,) = after["files"]
        assert file["in_gallery"] is True
        assert file["owned_by_other"] is False
        assert file["gallery_audiences"] == [
            {"legacy_id": str(garden.id), "legacy_name": "Garden"}
        ]
        # The gallery member reads the photo only through the gallery, and not
        # the story; the story's reader reads the photo through the story.
        assert (await can_read_media(db_session, photo, gardener.id)) == (
            True,
            "gallery_member",
        )
        assert not (await can_read_story(db_session, story, gardener.id))[0]
        assert (await can_read_media(db_session, photo, scene.member.id)) == (
            True,
            "story_reader",
        )

    async def test_another_members_gallery_photo_is_named_and_flagged(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        """photo-intake D7: the preview names the gallery that holds the photo
        and marks it as not the author's, so the web can say who sees it."""
        scene = await _scene(db_session)
        with _seed():
            photo = await _media(db_session, scene.member, galleries=(scene.karen,))
            story = await _story(db_session, author=scene.author, legacy=scene.karen)
            await db_session.commit()

        attached = await client.put(
            f"/api/world/v1/legacies/{scene.karen.id}/stories/{story.id}"
            f"/attachments/{photo.id}",
            json={"role": "illustration"},
            headers=_h(scene.author),
        )
        assert attached.status_code == 200, attached.text

        body = (await _preview(client, scene.author, scene.karen, story)).json()
        (file,) = body["files"]
        assert file["media_id"] == str(photo.id)
        assert file["owned_by_other"] is True
        assert file["in_gallery"] is True
        assert file["gallery_audiences"] == [
            {"legacy_id": str(scene.karen.id), "legacy_name": "Karen"}
        ]

    async def test_only_the_author_previews(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        story, _media_row = await _captured(db_session, scene)
        response = await _preview(client, scene.member, scene.karen, story)
        assert response.status_code == 403

        draft, _ = await _captured(db_session, scene, status="draft")
        assert (
            await _preview(client, scene.member, scene.karen, draft)
        ).status_code == 404
        # A story not in the route legacy answers 404, even to its author.
        with _seed():
            await _member(db_session, scene.pat, scene.author, "advocate")
            await db_session.commit()
        assert (
            await _preview(client, scene.author, scene.pat, story)
        ).status_code == 404

    async def test_preview_legacies_must_be_the_authors(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        story, _media_row = await _captured(db_session, scene)
        response = await _preview(
            client, scene.author, scene.karen, story, legacy_ids=[str(scene.pat.id)]
        )
        assert response.status_code == 422


# ---------------------------------------------------------------------------
# Confirming an audience that moved
# ---------------------------------------------------------------------------


class TestConfirmedAudience:
    async def _share(
        self,
        client: AsyncClient,
        scene: Scene,
        story: Story,
        token: str | None,
    ) -> Response:
        body: dict[str, Any] = {
            "visibility": "private",
            "legacies": [{"legacy_id": str(scene.karen.id), "role": "primary"}],
        }
        if token is not None:
            body["confirmed_audience"] = token
        return await client.put(
            f"/api/stories/{story.id}", json=body, headers=_h(scene.author)
        )

    async def _token(
        self, client: AsyncClient, scene: Scene, story: Story
    ) -> dict[str, Any]:
        response = await _preview(
            client,
            scene.author,
            scene.karen,
            story,
            visibility="private",
            legacy_ids=[str(scene.karen.id)],
        )
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body

    async def test_a_link_added_before_confirmation(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        story, _media_row = await _captured(db_session, scene, visibility="personal")
        first = await self._token(client, scene, story)
        assert set(_named(first)) == {str(scene.karen.id)}

        await _link(db_session, scene)
        before = await _changes(db_session)
        stale = await self._share(client, scene, story, first["audience_version"])

        assert stale.status_code == 409
        detail = stale.json()["detail"]
        assert detail["code"] == "audience_changed"
        refreshed = detail["audience"]
        assert set(_named(refreshed)) == {str(scene.karen.id), str(scene.pat.id)}
        assert refreshed["audience_version"] != first["audience_version"]
        assert await _visibility(db_session, story) == "personal"
        assert await _changes(db_session) == before

        confirmed = await self._share(
            client, scene, story, refreshed["audience_version"]
        )
        assert confirmed.status_code == 200, confirmed.text
        assert await _visibility(db_session, story) == "private"

    async def test_a_link_removed_before_confirmation(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        story, _media_row = await _captured(db_session, scene, visibility="personal")
        link = await _link(db_session, scene)
        first = await self._token(client, scene, story)
        assert set(_named(first)) == {str(scene.karen.id), str(scene.pat.id)}

        with _seed():
            link.status = "revoked"
            await db_session.commit()
        stale = await self._share(client, scene, story, first["audience_version"])

        assert stale.status_code == 409
        refreshed = stale.json()["detail"]["audience"]
        assert set(_named(refreshed)) == {str(scene.karen.id)}
        assert await _visibility(db_session, story) == "personal"

    async def test_a_photo_added_to_a_gallery_before_confirmation(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        story, media = await _captured(db_session, scene, visibility="personal")
        first = await self._token(client, scene, story)
        assert first["files"][0]["gallery_audiences"] == []

        with _seed():
            db_session.add(
                MediaLegacy(
                    media_id=media.id,
                    legacy_id=scene.karen.id,
                    role="primary",
                    position=0,
                )
            )
            await db_session.commit()
        stale = await self._share(client, scene, story, first["audience_version"])

        assert stale.status_code == 409
        refreshed = stale.json()["detail"]["audience"]
        assert [g["legacy_id"] for g in refreshed["files"][0]["gallery_audiences"]] == [
            str(scene.karen.id)
        ]
        assert refreshed["audience_version"] != first["audience_version"]
        assert await _visibility(db_session, story) == "personal"

    async def test_an_unchanged_audience_or_no_token_proceeds(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        story, _media_row = await _captured(db_session, scene, visibility="personal")
        token = (await self._token(client, scene, story))["audience_version"]
        assert (await self._share(client, scene, story, token)).status_code == 200

        other, _ = await _captured(db_session, scene, visibility="personal")
        assert (await self._share(client, scene, other, None)).status_code == 200

    async def test_ordinary_stories_ignore_the_token(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        with _seed():
            story = await _story(
                db_session,
                author=scene.author,
                legacy=scene.karen,
                visibility="personal",
            )
            await db_session.commit()
        response = await self._share(client, scene, story, "stale")
        assert response.status_code == 200, response.text

    async def test_evolution_accept_checks_the_token(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        with _seed():
            story, session = await _story_with_session(
                db_session, scene.author, scene.karen, status="draft", draft=True
            )
            media = await _media(db_session, scene.author)
            await _attach(db_session, story, media)
            await db_session.commit()
        token = (await self._token(client, scene, story))["audience_version"]
        await _link(db_session, scene)

        with pytest.raises(HTTPException) as exc:
            await story_evolution.accept_session(
                db_session,
                session.id,
                story.id,
                scene.author.id,
                BackgroundTasks(),
                visibility="private",
                confirmed_audience=token,
            )
        assert exc.value.status_code == 409
        await db_session.rollback()
        await db_session.refresh(story)
        assert story.status == "draft"


class TestAudienceDigest:
    """The token covers every field the preview shows about who can read."""

    @staticmethod
    def _link_to(via: UUID, target: UUID) -> WorldAudienceLegacy:
        return WorldAudienceLegacy(
            legacy_id=target,
            legacy_name="Pat",
            via="link",
            via_legacy_id=via,
            member_count=2,
        )

    async def test_a_link_rerouted_through_another_legacy_changes_the_token(
        self,
    ) -> None:
        pat, first, second = uuid4(), uuid4(), uuid4()
        before = audience_digest("private", [self._link_to(first, pat)], [])
        after = audience_digest("private", [self._link_to(second, pat)], [])
        assert before != after

    async def test_gallery_audiences_change_the_token_but_not_their_order(
        self,
    ) -> None:
        def file(galleries: list[UUID]) -> WorldAudienceFile:
            return WorldAudienceFile(
                media_id=media_id,
                filename="photo.jpg",
                content_type="image/jpeg",
                role="source",
                in_gallery=bool(galleries),
                gallery_audiences=[
                    WorldAudienceGalleryLegacy(legacy_id=g, legacy_name="x")
                    for g in galleries
                ],
            )

        media_id, a, b = uuid4(), uuid4(), uuid4()
        assert audience_digest("private", [], [file([])]) != audience_digest(
            "private", [], [file([a])]
        )
        assert audience_digest("private", [], [file([a, b])]) == audience_digest(
            "private", [], [file([b, a])]
        )
