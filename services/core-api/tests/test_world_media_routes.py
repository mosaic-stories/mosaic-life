"""World media operations (story-attachments design D5; task 6.1)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient, Response
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.models.associations import MediaLegacy
from app.models.legacy import Legacy, LegacyMember
from app.models.media import Media
from app.models.story import Story
from app.models.story_attachment import StoryAttachment
from app.models.user import User
from app.models.world import WorldChange
from app.routes import world_media as world_media_routes
from tests.conftest import create_auth_headers_for_user
from tests.photo_details_support import run_photo_details
from tests.services.photo_fixtures import plain_jpeg
from tests.test_media_access import (
    _attach,
    _legacy,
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

_WIRE: list[WorldTripwire] = []

PHOTO = plain_jpeg().data


@pytest.fixture(autouse=True)
def _wire(media_tripwire: WorldTripwire) -> None:
    _WIRE[:] = [media_tripwire]


def _seed() -> Any:
    """Seed rows directly without tripping the wire (the routes under test run armed)."""
    return _WIRE[0].paused()


@dataclass
class Scene:
    legacy: Legacy
    owner: User  # advocate: uploads, writes
    reader: User  # advocate, a different author
    admirer: User


async def _scene(db: AsyncSession) -> Scene:
    with _seed():
        creator = await _user(db, "creator")
        legacy = await _legacy(db, "World Media Legacy", creator)
        owner = await _user(db, "owner")
        reader = await _user(db, "reader")
        admirer = await _user(db, "admirer")
        await _member(db, legacy, owner, "advocate")
        await _member(db, legacy, reader, "advocate")
        await _member(db, legacy, admirer, "admirer")
        await db.commit()
    return Scene(legacy=legacy, owner=owner, reader=reader, admirer=admirer)


def _base(legacy: Legacy | UUID) -> str:
    lid = legacy.id if isinstance(legacy, Legacy) else legacy
    return f"/api/world/v1/legacies/{lid}"


def _h(user: User) -> dict[str, str]:
    return create_auth_headers_for_user(user)


async def _create(
    client: AsyncClient,
    user: User,
    legacy: Legacy,
    *,
    size: int = 12,
    gallery: bool | None = None,
    **extra: Any,
) -> Response:
    body: dict[str, Any] = {
        "filename": "private-name.jpg",
        "content_type": "image/jpeg",
        "size_bytes": size,
        **extra,
    }
    if gallery is not None:
        body["gallery"] = gallery
    return await client.post(
        f"{_base(legacy)}/media/uploads", json=body, headers=_h(user)
    )


async def _put_file(
    client: AsyncClient,
    user: User,
    upload: dict[str, Any],
    size: int,
    content: bytes | None = None,
) -> None:
    response = await client.put(
        upload["upload_url"],
        content=b"x" * size if content is None else content,
        headers={**_h(user), **upload["upload_headers"]},
    )
    assert response.status_code == 200


async def _uploaded(
    client: AsyncClient,
    user: User,
    legacy: Legacy,
    *,
    gallery: bool | None = None,
) -> dict[str, Any]:
    """A real JPEG uploaded, so the photo.details job can prepare it."""
    response = await _create(client, user, legacy, size=len(PHOTO), gallery=gallery)
    assert response.status_code == 201, response.text
    upload: dict[str, Any] = response.json()
    await _put_file(client, user, upload, len(PHOTO), PHOTO)
    return upload


async def _confirm(
    client: AsyncClient, user: User, legacy: Legacy | UUID, media_id: str
) -> Response:
    return await client.post(
        f"{_base(legacy)}/media/{media_id}/confirm", headers=_h(user)
    )


def _att(legacy: Legacy, story: Story, media_id: str | UUID) -> str:
    return f"{_base(legacy)}/stories/{story.id}/attachments/{media_id}"


async def _published_story(db: AsyncSession, scene: Scene) -> Story:
    with _seed():
        story = await _story(db, author=scene.owner, legacy=scene.legacy)
        await db.commit()
    return story


async def _noted_kinds(db: AsyncSession, legacy: Legacy) -> list[str]:
    rows = await db.execute(
        select(WorldChange.kind).where(WorldChange.legacy_id == legacy.id)
    )
    return list(rows.scalars().all())


class TestClientFlow:
    async def test_upload_confirm_attach_list_content(
        self, client: AsyncClient, db_session: AsyncSession, db_engine: AsyncEngine
    ) -> None:
        scene = await _scene(db_session)
        story = await _published_story(db_session, scene)

        created = await _create(client, scene.owner, scene.legacy, size=len(PHOTO))
        assert created.status_code == 201
        assert created.headers["cache-control"] == "private, no-store"
        upload = created.json()
        assert set(upload) == {"media_id", "upload_url", "upload_headers", "expires_at"}
        assert upload["upload_headers"] == {"Content-Type": "image/jpeg"}
        media_id = upload["media_id"]

        # The origin is stored before the URL is handed out, and the item is
        # outside every gallery.
        row = (
            await db_session.execute(select(Media).where(Media.id == UUID(media_id)))
        ).scalar_one()
        assert row.upload_legacy_id == scene.legacy.id
        assert row.owner_id == scene.owner.id
        assert row.confirmed_at is None
        assert (
            await db_session.scalar(select(func.count()).select_from(MediaLegacy)) == 0
        )

        await _put_file(client, scene.owner, upload, len(PHOTO), PHOTO)
        confirmed = await _confirm(client, scene.owner, scene.legacy, media_id)
        assert confirmed.status_code == 200, confirmed.text
        media = confirmed.json()
        assert media["id"] == media_id
        assert media["in_gallery"] is False
        assert media["size_bytes"] == len(PHOTO)
        assert (
            media["content_path"] == f"{_base(scene.legacy)}/media/{media_id}/content"
        )

        attached = await client.put(
            _att(scene.legacy, story, media_id),
            json={"role": "illustration"},
            headers=_h(scene.owner),
        )
        assert attached.status_code == 200, attached.text
        assert attached.json() == {
            "media_id": media_id,
            "role": "illustration",
            "position": 0,
            "range": None,
        }
        # Attaching never adds to a gallery.
        assert (
            await db_session.scalar(select(func.count()).select_from(MediaLegacy)) == 0
        )

        # Until the photo is prepared, the story's readers do not see it.
        listed = await client.get(
            f"{_base(scene.legacy)}/stories/{story.id}/attachments",
            headers=_h(scene.reader),
        )
        assert listed.json()["attachments"] == []
        assert len(await run_photo_details(db_engine, refresh=db_session)) == 1

        # A member who reads the private story sees the attachment and the file.
        listed = await client.get(
            f"{_base(scene.legacy)}/stories/{story.id}/attachments",
            headers=_h(scene.reader),
        )
        assert listed.status_code == 200
        items = listed.json()["attachments"]
        assert [i["media"]["id"] for i in items] == [media_id]
        assert items[0]["role"] == "illustration"
        assert items[0]["media"]["in_gallery"] is False

        for user in (scene.owner, scene.reader):
            content = await client.get(
                items[0]["media"]["content_path"],
                headers=_h(user),
                follow_redirects=False,
            )
            assert content.status_code == 307
            assert content.headers["location"].startswith("/media/")
            assert content.headers["cache-control"] == "private, no-store"

        kinds = await _noted_kinds(db_session, scene.legacy)
        assert "story.updated" in kinds
        # Releasing the photo announces it where the story is read.
        assert [k for k in kinds if k.startswith("media.")] == ["media.created"]

    async def test_gallery_upload_joins_gallery_only_when_asked(
        self, client: AsyncClient, db_session: AsyncSession, db_engine: AsyncEngine
    ) -> None:
        scene = await _scene(db_session)
        upload = await _uploaded(client, scene.owner, scene.legacy, gallery=True)
        media_id = upload["media_id"]
        assert (
            await db_session.scalar(
                select(func.count())
                .select_from(MediaLegacy)
                .where(MediaLegacy.legacy_id == scene.legacy.id)
            )
            == 1
        )
        # Unconfirmed: not listed, and a gallery member cannot open it.
        listing = await client.get(
            "/api/media/",
            params={"legacy_id": str(scene.legacy.id)},
            headers=_h(scene.reader),
        )
        assert media_id not in {m["id"] for m in listing.json()}
        content = f"{_base(scene.legacy)}/media/{media_id}/content"
        assert (
            await client.get(content, headers=_h(scene.reader), follow_redirects=False)
        ).status_code == 404

        confirmed = await _confirm(client, scene.owner, scene.legacy, media_id)
        assert confirmed.status_code == 200
        assert confirmed.json()["in_gallery"] is True
        # Held back until prepared (photo-intake D4).
        assert "media.created" not in await _noted_kinds(db_session, scene.legacy)
        listing = await client.get(
            "/api/media/",
            params={"legacy_id": str(scene.legacy.id)},
            headers=_h(scene.reader),
        )
        assert media_id not in {m["id"] for m in listing.json()}

        assert len(await run_photo_details(db_engine, refresh=db_session)) == 1
        assert "media.created" in await _noted_kinds(db_session, scene.legacy)

        listing = await client.get(
            "/api/media/",
            params={"legacy_id": str(scene.legacy.id)},
            headers=_h(scene.reader),
        )
        assert media_id in {m["id"] for m in listing.json()}
        opened = await client.get(
            content, headers=_h(scene.reader), follow_redirects=False
        )
        assert opened.status_code == 307

    async def test_unknown_request_fields_are_ignored(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        response = await _create(
            client, scene.owner, scene.legacy, consent={"x": 1}, parts=3
        )
        assert response.status_code == 201


class TestUploadRules:
    async def test_admirer_is_refused_every_write(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        story = await _published_story(db_session, scene)
        assert (await _create(client, scene.admirer, scene.legacy)).status_code == 403
        assert (
            await _confirm(client, scene.admirer, scene.legacy, str(uuid4()))
        ).status_code == 403
        assert (
            await client.put(
                _att(scene.legacy, story, uuid4()),
                json={"role": "source"},
                headers=_h(scene.admirer),
            )
        ).status_code == 403
        assert (
            await client.delete(
                _att(scene.legacy, story, uuid4()), headers=_h(scene.admirer)
            )
        ).status_code == 403
        assert await db_session.scalar(select(func.count()).select_from(Media)) == 0

    async def test_non_member_is_403_and_signed_out_401(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        with _seed():
            outsider = await _user(db_session, "outsider")
            await db_session.commit()
        assert (await _create(client, outsider, scene.legacy)).status_code == 403
        anonymous = await client.post(
            f"{_base(scene.legacy)}/media/uploads",
            json={"filename": "a.jpg", "content_type": "image/jpeg", "size_bytes": 1},
        )
        assert anonymous.status_code == 401

    async def test_type_and_size_are_validated_like_api_media(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        bad_type = await client.post(
            f"{_base(scene.legacy)}/media/uploads",
            json={
                "filename": "a.pdf",
                "content_type": "application/pdf",
                "size_bytes": 10,
            },
            headers=_h(scene.owner),
        )
        assert bad_type.status_code == 400
        too_big = await _create(
            client, scene.owner, scene.legacy, size=50 * 1024 * 1024
        )
        assert too_big.status_code == 400
        assert await db_session.scalar(select(func.count()).select_from(Media)) == 0

    async def test_filename_is_not_logged(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        scene = await _scene(db_session)
        with caplog.at_level("INFO", logger="app"):
            await _uploaded(client, scene.owner, scene.legacy)
        assert "private-name" not in caplog.text


class TestConfirm:
    async def test_origin_mismatch_is_refused_and_origin_confirms(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        """Same uploader in two legacies: confirming through B is refused."""
        scene = await _scene(db_session)
        with _seed():
            creator_b = await _user(db_session, "creatorb")
            other = await _legacy(db_session, "Other Legacy", creator_b)
            await _member(db_session, other, scene.owner, "advocate")
            await db_session.commit()

        upload = await _uploaded(client, scene.owner, scene.legacy)
        media_id = upload["media_id"]

        refused = await _confirm(client, scene.owner, other, media_id)
        assert refused.status_code == 404
        row = (
            await db_session.execute(select(Media).where(Media.id == UUID(media_id)))
        ).scalar_one()
        assert row.confirmed_at is None

        assert (
            await _confirm(client, scene.owner, scene.legacy, media_id)
        ).status_code == 200
        # Neither gallery lists the private upload.
        assert (
            await db_session.scalar(select(func.count()).select_from(MediaLegacy)) == 0
        )

    async def test_item_without_world_origin_is_not_confirmable_here(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        with _seed():
            with_media = await _media(db_session, scene.owner, confirmed=False)
            await db_session.commit()
        response = await _confirm(client, scene.owner, scene.legacy, str(with_media.id))
        assert response.status_code == 404

    async def test_older_api_confirms_for_owner_still_advocate_in_origin(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        upload = await _uploaded(client, scene.owner, scene.legacy)
        response = await client.post(
            f"/api/media/{upload['media_id']}/confirm", headers=_h(scene.owner)
        )
        assert response.status_code == 200, response.text
        row = (
            await db_session.execute(
                select(Media).where(Media.id == UUID(upload["media_id"]))
            )
        ).scalar_one()
        assert row.confirmed_at is not None

    @pytest.mark.parametrize("change", ["demoted", "removed"])
    async def test_older_api_refuses_owner_who_lost_the_origin_role(
        self, client: AsyncClient, db_session: AsyncSession, change: str
    ) -> None:
        scene = await _scene(db_session)
        upload = await _uploaded(client, scene.owner, scene.legacy)
        with _seed():
            member = (
                await db_session.execute(
                    select(LegacyMember).where(
                        LegacyMember.legacy_id == scene.legacy.id,
                        LegacyMember.user_id == scene.owner.id,
                    )
                )
            ).scalar_one()
            if change == "demoted":
                member.role = "admirer"
            else:
                await db_session.delete(member)
            await db_session.commit()

        response = await client.post(
            f"/api/media/{upload['media_id']}/confirm", headers=_h(scene.owner)
        )
        assert response.status_code == 404
        assert response.json()["detail"] == "Media not found"
        db_session.expire_all()
        row = (
            await db_session.execute(
                select(Media).where(Media.id == UUID(upload["media_id"]))
            )
        ).scalar_one()
        assert row.confirmed_at is None

    async def test_older_api_confirms_row_without_origin_as_before(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        created = await client.post(
            "/api/media/upload-url",
            json={
                "filename": "plain.jpg",
                "content_type": "image/jpeg",
                "size_bytes": 12,
            },
            headers=_h(scene.owner),
        )
        assert created.status_code in (200, 201), created.text
        upload = created.json()
        await _put_file(
            client,
            scene.owner,
            {**upload, "upload_headers": {"Content-Type": "image/jpeg"}},
            12,
        )
        media_id = upload["media_id"]
        row = (
            await db_session.execute(select(Media).where(Media.id == UUID(media_id)))
        ).scalar_one()
        assert row.upload_legacy_id is None
        response = await client.post(
            f"/api/media/{media_id}/confirm", headers=_h(scene.owner)
        )
        assert response.status_code == 200, response.text

    async def test_only_the_uploader_confirms(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        upload = await _uploaded(client, scene.owner, scene.legacy)
        # Unconfirmed items are invisible to others.
        assert (
            await _confirm(client, scene.reader, scene.legacy, upload["media_id"])
        ).status_code == 404

    async def test_size_mismatch_is_400_and_stays_pending(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        created = await _create(client, scene.owner, scene.legacy, size=12)
        upload = created.json()
        await _put_file(client, scene.owner, upload, 5)
        response = await _confirm(client, scene.owner, scene.legacy, upload["media_id"])
        assert response.status_code == 400
        row = (
            await db_session.execute(
                select(Media).where(Media.id == UUID(upload["media_id"]))
            )
        ).scalar_one()
        assert row.confirmed_at is None

    async def test_missing_file_is_400(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        created = await _create(client, scene.owner, scene.legacy)
        response = await _confirm(
            client, scene.owner, scene.legacy, created.json()["media_id"]
        )
        assert response.status_code == 400


class TestContent:
    async def test_media_outside_the_legacy_is_404(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        """Readable through legacy B, but neither in A's gallery nor on A's stories."""
        scene = await _scene(db_session)
        with _seed():
            creator_b = await _user(db_session, "creatorb")
            other = await _legacy(db_session, "Other Legacy", creator_b)
            await _member(db_session, other, scene.owner, "advocate")
            await _member(db_session, other, scene.reader, "admirer")
            in_other = await _media(db_session, scene.owner, galleries=(other,))
            await db_session.commit()

        path = f"/media/{in_other.id}/content"
        through_other = await client.get(
            _base(other) + path, headers=_h(scene.reader), follow_redirects=False
        )
        assert through_other.status_code == 307
        through_scene = await client.get(
            _base(scene.legacy) + path, headers=_h(scene.reader), follow_redirects=False
        )
        assert through_scene.status_code == 404

    async def test_unattached_private_upload_is_owner_only_and_out_of_scope(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        upload = await _uploaded(client, scene.owner, scene.legacy)
        await _confirm(client, scene.owner, scene.legacy, upload["media_id"])
        path = f"{_base(scene.legacy)}/media/{upload['media_id']}/content"
        # Not in the gallery and on no story: out of this legacy's scope, even
        # for the owner; others cannot read it at all.
        for user in (scene.owner, scene.reader):
            response = await client.get(path, headers=_h(user), follow_redirects=False)
            assert response.status_code == 404

    async def test_withdrawal_denies_the_next_request(
        self, client: AsyncClient, db_session: AsyncSession, db_engine: AsyncEngine
    ) -> None:
        scene = await _scene(db_session)
        story = await _published_story(db_session, scene)
        upload = await _uploaded(client, scene.owner, scene.legacy)
        await _confirm(client, scene.owner, scene.legacy, upload["media_id"])
        await run_photo_details(db_engine, refresh=db_session)
        await client.put(
            _att(scene.legacy, story, upload["media_id"]),
            json={"role": "source"},
            headers=_h(scene.owner),
        )
        path = f"{_base(scene.legacy)}/media/{upload['media_id']}/content"
        ok = await client.get(path, headers=_h(scene.reader), follow_redirects=False)
        assert ok.status_code == 307
        with _seed():
            story.visibility = "personal"
            db_session.add(story)
            await db_session.commit()
        denied = await client.get(
            path, headers=_h(scene.reader), follow_redirects=False
        )
        assert denied.status_code == 404


class TestAttachments:
    async def test_attach_rules(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        story = await _published_story(db_session, scene)
        mine = await _uploaded(client, scene.owner, scene.legacy)
        await _confirm(client, scene.owner, scene.legacy, mine["media_id"])
        pending = await _uploaded(client, scene.owner, scene.legacy)
        with _seed():
            theirs = await _media(db_session, scene.reader)
            await db_session.commit()

        async def put(user: User, media_id: str | UUID, **body: Any) -> Response:
            return await client.put(
                _att(scene.legacy, story, media_id),
                json={"role": "source", **body},
                headers=_h(user),
            )

        # A missing id and someone else's id answer identically.
        missing = await put(scene.owner, uuid4())
        someone_elses = await put(scene.owner, theirs.id)
        assert missing.status_code == someone_elses.status_code == 422
        assert missing.json() == someone_elses.json()
        # Unconfirmed, a non-author, a bad range and a story outside the legacy.
        assert (await put(scene.owner, pending["media_id"])).status_code == 422
        assert (await put(scene.reader, mine["media_id"])).status_code == 403
        bad_range = await put(
            scene.owner, mine["media_id"], range={"start_ms": 9, "end_ms": 1}
        )
        assert bad_range.status_code == 422
        with _seed():
            elsewhere = await _story(
                db_session,
                author=scene.owner,
                legacy=await _legacy(db_session, "Elsewhere", scene.owner),
            )
            await db_session.commit()
        outside = await client.put(
            _att(scene.legacy, elsewhere, mine["media_id"]),
            json={"role": "source"},
            headers=_h(scene.owner),
        )
        assert outside.status_code == 404
        assert (
            await db_session.scalar(select(func.count()).select_from(StoryAttachment))
            == 0
        )

    async def test_upsert_position_and_range(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        story = await _published_story(db_session, scene)
        ids = []
        for _ in range(2):
            up = await _uploaded(client, scene.owner, scene.legacy)
            await _confirm(client, scene.owner, scene.legacy, up["media_id"])
            ids.append(up["media_id"])
        first = await client.put(
            _att(scene.legacy, story, ids[0]),
            json={"role": "source"},
            headers=_h(scene.owner),
        )
        second = await client.put(
            _att(scene.legacy, story, ids[1]),
            json={"role": "illustration", "range": {"page": 3}},
            headers=_h(scene.owner),
        )
        assert first.json()["position"] == 0
        assert second.json()["position"] == 1
        assert second.json()["range"] == {"page": 3}
        # Re-attaching updates in place.
        again = await client.put(
            _att(scene.legacy, story, ids[0]),
            json={"role": "illustration", "position": 5},
            headers=_h(scene.owner),
        )
        assert again.json()["role"] == "illustration"
        assert again.json()["position"] == 5
        listed = await client.get(
            f"{_base(scene.legacy)}/stories/{story.id}/attachments",
            headers=_h(scene.owner),
        )
        assert [a["media"]["id"] for a in listed.json()["attachments"]] == [
            ids[1],
            ids[0],
        ]

    async def test_detach(self, client: AsyncClient, db_session: AsyncSession) -> None:
        scene = await _scene(db_session)
        story = await _published_story(db_session, scene)
        up = await _uploaded(client, scene.owner, scene.legacy)
        await _confirm(client, scene.owner, scene.legacy, up["media_id"])
        url = _att(scene.legacy, story, up["media_id"])
        await client.put(url, json={"role": "source"}, headers=_h(scene.owner))

        assert (await client.delete(url, headers=_h(scene.reader))).status_code == 403
        gone = await client.delete(url, headers=_h(scene.owner))
        assert gone.status_code == 204
        assert gone.content == b""
        assert (await client.delete(url, headers=_h(scene.owner))).status_code == 404
        assert (
            await client.delete(
                _att(scene.legacy, story, uuid4()), headers=_h(scene.owner)
            )
        ).status_code == 404
        # The media itself stays with its owner.
        assert (await db_session.get(Media, UUID(up["media_id"]))) is not None

    async def test_list_hides_what_the_viewer_cannot_read(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        story = await _published_story(db_session, scene)
        with _seed():
            readable = await _media(db_session, scene.owner)
            # Attached by someone who does not own it: grants nothing.
            planted = await _media(db_session, scene.reader)
            await _attach(db_session, story, readable, added_by=scene.owner)
            db_session.add(
                StoryAttachment(
                    story_id=story.id,
                    media_id=planted.id,
                    role="source",
                    position=1,
                    added_by=scene.owner.id,
                )
            )
            await db_session.commit()
        listed = await client.get(
            f"{_base(scene.legacy)}/stories/{story.id}/attachments",
            headers=_h(scene.admirer),
        )
        assert listed.status_code == 200
        assert [a["media"]["id"] for a in listed.json()["attachments"]] == [
            str(readable.id)
        ]

    async def test_list_404_for_other_authors_draft_and_other_legacy(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        with _seed():
            draft = await _story(
                db_session, author=scene.owner, legacy=scene.legacy, status="draft"
            )
            other_legacy = await _legacy(db_session, "Elsewhere", scene.owner)
            elsewhere = await _story(
                db_session, author=scene.owner, legacy=other_legacy
            )
            await db_session.commit()
        base = _base(scene.legacy)
        assert (
            await client.get(
                f"{base}/stories/{draft.id}/attachments", headers=_h(scene.reader)
            )
        ).status_code == 404
        assert (
            await client.get(
                f"{base}/stories/{draft.id}/attachments", headers=_h(scene.owner)
            )
        ).status_code == 200
        assert (
            await client.get(
                f"{base}/stories/{elsewhere.id}/attachments", headers=_h(scene.owner)
            )
        ).status_code == 404


class TestObservability:
    async def test_spans_carry_the_designed_attributes(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        exporter = InMemorySpanExporter()
        provider = TracerProvider()
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        monkeypatch.setattr(world_media_routes, "tracer", provider.get_tracer("test"))
        scene = await _scene(db_session)
        story = await _published_story(db_session, scene)
        upload = await _uploaded(client, scene.owner, scene.legacy)
        await _confirm(client, scene.owner, scene.legacy, upload["media_id"])
        url = _att(scene.legacy, story, upload["media_id"])
        await client.put(url, json={"role": "source"}, headers=_h(scene.owner))
        await client.get(
            f"{_base(scene.legacy)}/stories/{story.id}/attachments",
            headers=_h(scene.owner),
        )
        await client.delete(url, headers=_h(scene.owner))

        spans = {}
        for span in exporter.get_finished_spans():
            spans.setdefault(span.name, []).append(dict(span.attributes or {}))
        legacy = str(scene.legacy.id)
        assert spans["world.media.upload"][0] == {
            "legacy_id": legacy,
            "content_type": "image/jpeg",
            "gallery": False,
        }
        assert spans["world.media.confirm"][0]["outcome"] == "confirmed"
        write = spans["world.attachments.write"]
        assert [(w["action"], w["role"]) for w in write] == [
            ("attach", "source"),
            ("detach", "source"),
        ]
        assert write[0]["legacy_id"] == legacy
        assert write[0]["story_id"] == str(story.id)
        assert spans["world.attachments.list"][0]["count"] == 1


class TestRecordingUpload:
    async def test_consent(self, client: AsyncClient, db_session: AsyncSession) -> None:
        scene = await _scene(db_session)
        options = (
            await client.get(
                f"{_base(scene.legacy)}/recording-consent", headers=_h(scene.owner)
            )
        ).json()
        assert options["version"] == 1 and options["knows"] and options["deceased"]
        args = {"content_type": "audio/webm;codecs=opus", "filename": "test.webm"}
        for consent in (
            None,
            {"version": 0, "basis": "knows"},
            {"version": 1, "basis": "unknown"},
        ):
            response = await _create(
                client, scene.owner, scene.legacy, **args, consent=consent
            )
            assert response.status_code == 422
        valid = {"version": 1, "basis": "knows"}
        assert (
            await _create(
                client,
                scene.owner,
                scene.legacy,
                **args,
                consent=valid,
                size=600 * 1024**2,
            )
        ).status_code == 400
        assert (
            await _create(
                client, scene.owner, scene.legacy, **args, consent=valid, gallery=True
            )
        ).status_code == 422
        assert await db_session.scalar(select(func.count()).select_from(Media)) == 0
        response = await _create(
            client, scene.owner, scene.legacy, **args, consent=valid
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["mode"] == "parts" and body["part_count"] == 1
        item = await db_session.get(Media, UUID(body["media_id"]))
        assert (
            item
            and item.consent
            and item.consent["confirmed_by"] == str(scene.owner.id)
        )
        assert item.content_type == "audio/webm"
        assert (
            await _confirm(client, scene.owner, scene.legacy, body["media_id"])
        ).status_code == 400

    async def test_parts(self, client: AsyncClient, db_session: AsyncSession) -> None:
        scene = await _scene(db_session)
        with _seed():
            outsider = await _user(db_session, "outsider")
            await db_session.commit()
        body = (
            await _create(
                client,
                scene.owner,
                scene.legacy,
                filename="a.mp3",
                content_type="audio/mpeg",
                consent={"version": 1, "basis": "deceased"},
            )
        ).json()
        url = f"{_base(scene.legacy)}/media/{body['media_id']}/upload"
        for user in (scene.reader, outsider):
            assert (await client.get(url, headers=_h(user))).status_code == 404
            assert (
                await client.post(
                    url + "/parts", headers=_h(user), json={"part_numbers": [1]}
                )
            ).status_code == 404
            assert (await client.delete(url, headers=_h(user))).status_code == 404
        h = _h(scene.owner)
        assert (
            await client.post(url + "/parts", headers=h, json={"part_numbers": [2]})
        ).status_code == 422
        part = (
            await client.post(url + "/parts", headers=h, json={"part_numbers": [1]})
        ).json()["parts"][0]
        assert (
            await client.put(part["url"], headers=_h(scene.reader), content=b"x" * 12)
        ).status_code == 404
        put = await client.put(part["url"], headers=h, content=b"x" * 12)
        assert put.status_code == 200, put.text
        assert (await client.get(url, headers=h)).json()["received"] == [
            {"number": 1, "size": 12, "etag": put.headers["etag"]}
        ]
        assert (await client.delete(url, headers=h)).status_code == 204
        assert (await client.get(url, headers=h)).status_code == 404

    @pytest.mark.parametrize(
        "case", ["webm", "mp3", "text", "video", "oversize", "long"]
    )
    async def test_complete(
        self,
        case: str,
        client: AsyncClient,
        db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import shutil
        import subprocess
        from app.config import get_settings
        from app.adapters.storage import get_storage_adapter

        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            pytest.skip("requires audio tools")
        scene = await _scene(db_session)
        command = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=2"]
        if case == "video":
            command += [
                "-f",
                "lavfi",
                "-i",
                "color=size=32x32:duration=2",
                "-c:v",
                "libvpx",
            ]
        webm = case in ("webm", "video")
        command += ["-c:a", "libopus", "-f", "webm"] if webm else ["-f", "mp3"]
        payload = (
            b"not music"
            if case == "text"
            else subprocess.check_output([*command, "pipe:1"])
        )
        body = (
            await _create(
                client,
                scene.owner,
                scene.legacy,
                size=len(payload),
                filename="a",
                content_type="audio/webm" if webm else "audio/mpeg",
                consent={"version": 1, "basis": "knows"},
            )
        ).json()
        mid = UUID(body["media_id"])
        media = await db_session.get(Media, mid)
        assert media
        path = media.storage_path
        url = f"{_base(scene.legacy)}/media/{mid}/upload"
        h = _h(scene.owner)
        part = (
            await client.post(url + "/parts", headers=h, json={"part_numbers": [1]})
        ).json()["parts"][0]
        put = await client.put(part["url"], headers=h, content=payload)
        data = {"parts": [{"number": 1, "etag": put.headers["etag"]}]}
        assert (
            await client.post(url + "/complete", headers=_h(scene.reader), json=data)
        ).status_code == 404
        if case == "long":
            monkeypatch.setattr(get_settings(), "max_audio_seconds", 1)
        if case == "oversize":
            from app.models.media import MediaUpload

            upload = await db_session.get(MediaUpload, mid)
            assert upload
            upload.declared_size += 1
            await db_session.commit()
        response = await client.post(url + "/complete", headers=h, json=data)
        if case in ("webm", "mp3"):
            assert response.status_code == 200, response.text
            assert response.json()["duration_ms"] == pytest.approx(2000, abs=120)
        else:
            assert response.status_code == 400, response.text
            assert await db_session.get(Media, mid) is None
            assert not get_storage_adapter().file_exists(path)


async def test_sweep_unfinished(client: AsyncClient, db_session: AsyncSession) -> None:
    from datetime import UTC, datetime, timedelta
    from app.services.capture.sweep_media import sweep
    from app.adapters.storage import get_storage_adapter

    scene = await _scene(db_session)
    image = await _uploaded(client, scene.owner, scene.legacy)
    audio = (
        await _create(
            client,
            scene.owner,
            scene.legacy,
            filename="a.mp3",
            content_type="audio/mpeg",
            consent={"version": 1, "basis": "knows"},
        )
    ).json()
    now = datetime.now(UTC)
    item = await db_session.get(Media, UUID(image["media_id"]))
    assert item
    storage = get_storage_adapter()
    path = item.storage_path
    await sweep(db_session, now + timedelta(days=1))
    assert not storage.file_exists(path)
    assert await db_session.get(Media, UUID(audio["media_id"]))
    await sweep(db_session, now + timedelta(days=7))
    assert not await db_session.get(Media, UUID(audio["media_id"]))
