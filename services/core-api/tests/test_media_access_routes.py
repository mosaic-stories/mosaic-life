"""The media routes apply the one media decision (story-attachments D1, D3).

Covers the media-access spec's "Every surface uses the same media decision"
and "Reading a media item grants no right to change it" on ``/api/media``.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.associations import MediaPerson, MediaTag
from app.models.legacy import Legacy
from app.models.media import Media
from app.models.person import Person
from app.models.tag import Tag
from app.models.user import User
from tests.conftest import create_auth_headers_for_user
from tests.world_tripwire import WorldTripwire
from tests.test_media_access import (
    _attach,
    _legacy,
    _media,
    _member,
    _story,
    _user,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("media_tripwire")]


@dataclass
class Scene:
    legacy: Legacy
    owner: User  # media owner, advocate of `legacy`
    reader: User  # admirer of `legacy`
    tag: Tag
    person: Person


async def _scene(db: AsyncSession) -> Scene:
    creator = await _user(db, "creator")
    legacy = await _legacy(db, "Route Legacy", creator)
    owner = await _user(db, "owner")
    reader = await _user(db, "reader")
    await _member(db, legacy, owner, "advocate")
    await _member(db, legacy, reader, "admirer")
    tag = Tag(name="family", legacy_id=legacy.id, created_by=owner.id)
    person = Person(canonical_name="Grandma")
    db.add_all([tag, person])
    await db.flush()
    return Scene(legacy=legacy, owner=owner, reader=reader, tag=tag, person=person)


async def _with_tag_and_person(db: AsyncSession, scene: Scene, media: Media) -> None:
    db.add(MediaTag(media_id=media.id, tag_id=scene.tag.id))
    db.add(MediaPerson(media_id=media.id, person_id=scene.person.id, role="subject"))
    await db.flush()


async def _listed_ids(
    client: AsyncClient, headers: dict[str, str], legacy: Legacy | None
) -> set[str]:
    params = {"legacy_id": str(legacy.id)} if legacy is not None else None
    response = await client.get("/api/media/", params=params, headers=headers)
    assert response.status_code == 200
    return {item["id"] for item in response.json()}


async def _unreadable_draft_only(db: AsyncSession, scene: Scene) -> Media:
    """In no gallery, attached only to the owner's draft (author-only)."""
    media = await _media(db, scene.owner)
    draft = await _story(db, author=scene.owner, legacy=scene.legacy, status="draft")
    await _attach(db, draft, media, added_by=scene.owner)
    return media


async def _unreadable_unconfirmed(db: AsyncSession, scene: Scene) -> Media:
    """In the reader's gallery, but its upload was never confirmed."""
    return await _media(db, scene.owner, galleries=(scene.legacy,), confirmed=False)


MakeMedia = Callable[[AsyncSession, Scene], Awaitable[Media]]


@pytest.mark.parametrize(
    "make_media",
    [_unreadable_draft_only, _unreadable_unconfirmed],
    ids=["draft_only", "unconfirmed"],
)
async def test_unreadable_media_is_404_on_every_surface(
    client: AsyncClient, db_session: AsyncSession, make_media: MakeMedia
) -> None:
    scene = await _scene(db_session)
    media = await make_media(db_session, scene)
    await _with_tag_and_person(db_session, scene, media)
    await db_session.commit()

    reader = create_auth_headers_for_user(scene.reader)
    base = f"/api/media/{media.id}"

    # Reads: detail, content, tags, people.
    for path in (base, f"{base}/content", f"{base}/tags", f"{base}/people"):
        response = await client.get(path, headers=reader, follow_redirects=False)
        assert response.status_code == 404, path

    # Writes do not disclose the item either.
    writes = [
        await client.put(base, headers=reader, json={"caption": "x"}),
        await client.post(
            f"{base}/tags",
            params={"legacy_id": str(scene.legacy.id)},
            headers=reader,
            json={"name": "new"},
        ),
        await client.delete(f"{base}/tags/{scene.tag.id}", headers=reader),
        await client.post(f"{base}/people", headers=reader, json={"name": "Someone"}),
        await client.delete(f"{base}/people/{scene.person.id}", headers=reader),
        await client.delete(base, headers=reader),
    ]
    assert [r.status_code for r in writes] == [404] * len(writes)

    # Lists: absent from the gallery the reader can see.
    assert str(media.id) not in await _listed_ids(client, reader, scene.legacy)

    # The owner can still open it.
    owner = create_auth_headers_for_user(scene.owner)
    assert (await client.get(base, headers=owner)).status_code == 200


async def test_unconfirmed_upload_not_listed_even_for_owner(
    client: AsyncClient,
    db_session: AsyncSession,
    media_tripwire: WorldTripwire,
) -> None:
    """media-upload-integrity: an abandoned upload lists nowhere; old rows do."""
    with media_tripwire.paused():
        scene = await _scene(db_session)
        pending = await _media(
            db_session, scene.owner, galleries=(scene.legacy,), confirmed=False
        )
        confirmed = await _media(db_session, scene.owner, galleries=(scene.legacy,))
        await db_session.commit()

    owner = create_auth_headers_for_user(scene.owner)
    reader = create_auth_headers_for_user(scene.reader)
    for headers, legacy in (
        (owner, None),
        (owner, scene.legacy),
        (reader, scene.legacy),
    ):
        ids = await _listed_ids(client, headers, legacy)
        assert str(confirmed.id) in ids
        assert str(pending.id) not in ids


async def test_backfilled_row_still_lists(
    client: AsyncClient,
    db_session: AsyncSession,
    media_tripwire: WorldTripwire,
) -> None:
    """A row that predates the column (confirmed_at backfilled to created_at)
    keeps showing in the gallery and the owner's list."""
    with media_tripwire.paused():
        scene = await _scene(db_session)
        old = await _media(db_session, scene.owner, galleries=(scene.legacy,))
        old.confirmed_at = old.created_at
        await db_session.commit()

    owner = create_auth_headers_for_user(scene.owner)
    reader = create_auth_headers_for_user(scene.reader)
    for headers, legacy in (
        (owner, None),
        (owner, scene.legacy),
        (reader, scene.legacy),
    ):
        assert str(old.id) in await _listed_ids(client, headers, legacy)


async def test_listed_media_can_be_opened(
    client: AsyncClient,
    db_session: AsyncSession,
    media_tripwire: WorldTripwire,
) -> None:
    """Every item the gallery list returns, the same user can open."""
    with media_tripwire.paused():
        scene = await _scene(db_session)
        await _media(db_session, scene.owner, galleries=(scene.legacy,))
        await _media(
            db_session, scene.owner, galleries=(scene.legacy,), confirmed=False
        )
        await _unreadable_draft_only(db_session, scene)
        await db_session.commit()

    reader = create_auth_headers_for_user(scene.reader)
    ids = await _listed_ids(client, reader, scene.legacy)
    assert len(ids) == 1
    for media_id in ids:
        response = await client.get(
            f"/api/media/{media_id}/content", headers=reader, follow_redirects=False
        )
        assert response.status_code == 307
        assert response.headers["cache-control"] == "private, no-store"


async def test_reader_through_story_cannot_change_media(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """A reader through an attached story sees the photo but may not change it."""
    scene = await _scene(db_session)
    media = await _media(db_session, scene.owner)  # in no gallery
    media.caption = "Original caption"
    story = await _story(db_session, author=scene.owner, legacy=scene.legacy)
    await _attach(db_session, story, media, added_by=scene.owner)
    await _with_tag_and_person(db_session, scene, media)
    await db_session.commit()

    reader = create_auth_headers_for_user(scene.reader)
    media_id, tag_id, person_id = media.id, scene.tag.id, scene.person.id
    base = f"/api/media/{media_id}"

    detail = await client.get(base, headers=reader)
    assert detail.status_code == 200
    assert detail.json()["caption"] == "Original caption"
    for path in (f"{base}/tags", f"{base}/people"):
        assert (await client.get(path, headers=reader)).status_code == 200
    content = await client.get(
        f"{base}/content", headers=reader, follow_redirects=False
    )
    assert content.status_code == 307

    refused = [
        await client.put(base, headers=reader, json={"caption": "Changed"}),
        await client.post(
            f"{base}/tags",
            params={"legacy_id": str(scene.legacy.id)},
            headers=reader,
            json={"name": "new"},
        ),
        await client.delete(f"{base}/tags/{tag_id}", headers=reader),
        await client.post(f"{base}/people", headers=reader, json={"name": "Someone"}),
        await client.delete(f"{base}/people/{person_id}", headers=reader),
        await client.delete(base, headers=reader),
    ]
    assert [r.status_code for r in refused] == [403] * len(refused)

    db_session.expire_all()
    stored = (
        await db_session.execute(select(Media).where(Media.id == media_id))
    ).scalar_one()
    assert stored.caption == "Original caption"
    tags = (
        (
            await db_session.execute(
                select(MediaTag.tag_id).where(MediaTag.media_id == media_id)
            )
        )
        .scalars()
        .all()
    )
    assert list(tags) == [tag_id]
    people = (
        (
            await db_session.execute(
                select(MediaPerson.person_id).where(MediaPerson.media_id == media_id)
            )
        )
        .scalars()
        .all()
    )
    assert list(people) == [person_id]


async def test_gallery_member_can_change_caption(
    client: AsyncClient,
    db_session: AsyncSession,
    media_tripwire: WorldTripwire,
) -> None:
    """The manage rule still lets a gallery member edit (D3)."""
    with media_tripwire.paused():
        scene = await _scene(db_session)
        media = await _media(db_session, scene.owner, galleries=(scene.legacy,))
        await db_session.commit()

    reader = create_auth_headers_for_user(scene.reader)
    response = await client.put(
        f"/api/media/{media.id}", headers=reader, json={"caption": "Edited"}
    )
    assert response.status_code == 200
    assert response.json()["caption"] == "Edited"
    # Deletion stays owner-only.
    assert (
        await client.delete(f"/api/media/{media.id}", headers=reader)
    ).status_code == 403


async def test_member_of_two_galleries_reads_and_edits(
    client: AsyncClient,
    db_session: AsyncSession,
    media_tripwire: WorldTripwire,
) -> None:
    """Membership of several associated legacies is not a multi-row error."""
    with media_tripwire.paused():
        scene = await _scene(db_session)
        second = await _legacy(db_session, "Second", scene.owner)
        await _member(db_session, second, scene.reader, "admirer")
        media = await _media(db_session, scene.owner, galleries=(scene.legacy, second))
        await db_session.commit()

    reader = create_auth_headers_for_user(scene.reader)
    base = f"/api/media/{media.id}"
    assert (await client.get(base, headers=reader)).status_code == 200
    response = await client.put(base, headers=reader, json={"caption": "Both"})
    assert response.status_code == 200


async def test_upload_requires_membership_of_every_gallery(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """An upload may not add to a gallery of a legacy the uploader is not in."""
    scene = await _scene(db_session)
    outsider_creator = await _user(db_session, "elsewhere")
    elsewhere = await _legacy(db_session, "Elsewhere", outsider_creator)
    second = await _legacy(db_session, "Second", scene.reader)
    await db_session.commit()

    reader = create_auth_headers_for_user(scene.reader)

    def body(*legacies: Legacy) -> dict[str, object]:
        return {
            "filename": "photo.jpg",
            "content_type": "image/jpeg",
            "size_bytes": 1024,
            "legacies": [
                {"legacy_id": str(leg.id), "role": "primary", "position": i}
                for i, leg in enumerate(legacies)
            ],
        }

    refused = await client.post(
        "/api/media/upload-url", headers=reader, json=body(scene.legacy, elsewhere)
    )
    assert refused.status_code == 403

    # Member of both: previously a multi-row error.
    allowed = await client.post(
        "/api/media/upload-url", headers=reader, json=body(scene.legacy, second)
    )
    assert allowed.status_code == 201
