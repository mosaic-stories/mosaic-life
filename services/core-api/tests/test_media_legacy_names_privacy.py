"""A media item's galleries are listed only as far as the viewer may know them.

A photo can sit in a public legacy's gallery and a private one. Reading it
(the user's media list, a legacy's gallery list, the detail route, an update)
names only the gallery legacies the viewer may know (``legacy_known_to``:
public, or one they are an active member of), so it never tells a reader the
name or id of a private legacy they are not a member of. Who may read the item
is unchanged (``media_access``); only the listed legacies are filtered.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.associations import MediaLegacy, StoryLegacy
from app.models.legacy import Legacy, LegacyMember
from app.models.media import Media
from app.models.person import Person
from app.models.story import Story
from app.models.story_attachment import StoryAttachment
from app.models.user import User
from app.services.activity import enrich_entities
from app.services.media import _known_legacy_names
from tests.conftest import create_auth_headers_for_user

PUBLIC_NAME = "Open Gallery"
PRIVATE_NAME = "Hidden Gallery"


@dataclass
class World:
    public: Legacy
    private: Legacy
    # test_user: creator of both, owns ``photo``. test_user_2: admirer of both.
    # test_user_3: member of neither, reads ``photo`` through a public story.
    # test_user_4: advocate of the public one only; owns ``lone_photo``.
    photo: Media  # in the private gallery (position 0) and the public one (1)
    lone_photo: Media  # same galleries, owned by someone who left the private one


async def _legacy(
    db: AsyncSession, creator: User, name: str, visibility: str
) -> Legacy:
    person = Person(canonical_name=name)
    db.add(person)
    await db.flush()
    legacy = Legacy(
        name=name, created_by=creator.id, visibility=visibility, person_id=person.id
    )
    db.add(legacy)
    await db.flush()
    db.add(LegacyMember(legacy_id=legacy.id, user_id=creator.id, role="creator"))
    return legacy


async def _photo(
    db: AsyncSession, owner: User, private: Legacy, public: Legacy
) -> Media:
    media = Media(
        owner_id=owner.id,
        filename="photo.jpg",
        content_type="image/jpeg",
        size_bytes=1024,
        storage_path=f"users/{owner.id}/{uuid4()}.jpg",
        confirmed_at=datetime.now(UTC),
        prepared_at=datetime.now(UTC),
    )
    db.add(media)
    await db.flush()
    db.add(
        MediaLegacy(media_id=media.id, legacy_id=private.id, role="primary", position=0)
    )
    db.add(
        MediaLegacy(
            media_id=media.id, legacy_id=public.id, role="secondary", position=1
        )
    )
    return media


@pytest_asyncio.fixture
async def world(
    db_session: AsyncSession,
    test_user: User,
    test_user_2: User,
    test_user_4: User,
) -> World:
    public = await _legacy(db_session, test_user, PUBLIC_NAME, "public")
    private = await _legacy(db_session, test_user, PRIVATE_NAME, "private")
    for legacy in (public, private):
        db_session.add(
            LegacyMember(legacy_id=legacy.id, user_id=test_user_2.id, role="admirer")
        )
    db_session.add(
        LegacyMember(legacy_id=public.id, user_id=test_user_4.id, role="advocate")
    )
    photo = await _photo(db_session, test_user, private, public)
    # As if test_user_4 added it while a member of the private legacy, then left.
    lone_photo = await _photo(db_session, test_user_4, private, public)

    # A public story in the public legacy, with the owner's photo attached:
    # anyone signed in may read the photo through it.
    story = Story(
        author_id=test_user.id,
        title="Open story",
        content="Body",
        visibility="public",
        status="published",
    )
    db_session.add(story)
    await db_session.flush()
    db_session.add(
        StoryLegacy(story_id=story.id, legacy_id=public.id, role="primary", position=0)
    )
    db_session.add(
        StoryAttachment(
            story_id=story.id,
            media_id=photo.id,
            role="illustration",
            position=0,
            added_by=test_user.id,
        )
    )
    await db_session.commit()
    return World(public, private, photo, lone_photo)


def _names(item: dict[str, Any]) -> list[str]:
    return [entry["legacy_name"] for entry in item["legacies"]]


def _by_id(items: list[dict[str, Any]], media: Media) -> dict[str, Any]:
    return next(item for item in items if item["id"] == str(media.id))


class TestMediaDetail:
    @pytest.mark.asyncio
    async def test_non_member_reading_through_a_story_sees_only_the_public_gallery(
        self, client: AsyncClient, world: World, test_user_3: User
    ):
        response = await client.get(
            f"/api/media/{world.photo.id}",
            headers=create_auth_headers_for_user(test_user_3),
        )
        assert response.status_code == 200
        assert response.json()["legacies"] == [
            {
                "legacy_id": str(world.public.id),
                "legacy_name": PUBLIC_NAME,
                "role": "secondary",
                "position": 1,
            }
        ]
        assert PRIVATE_NAME not in response.text
        assert str(world.private.id) not in response.text

    @pytest.mark.asyncio
    async def test_member_of_both_sees_both(
        self, client: AsyncClient, world: World, test_user_2: User
    ):
        response = await client.get(
            f"/api/media/{world.photo.id}",
            headers=create_auth_headers_for_user(test_user_2),
        )
        assert response.status_code == 200
        assert _names(response.json()) == [PRIVATE_NAME, PUBLIC_NAME]

    @pytest.mark.asyncio
    async def test_update_response_names_only_known_galleries(
        self, client: AsyncClient, world: World, test_user_4: User
    ):
        # test_user_4 manages the item as a member of the public gallery.
        response = await client.put(
            f"/api/media/{world.photo.id}",
            json={"caption": "A caption"},
            headers=create_auth_headers_for_user(test_user_4),
        )
        assert response.status_code == 200
        assert _names(response.json()) == [PUBLIC_NAME]
        assert PRIVATE_NAME not in response.text
        assert str(world.private.id) not in response.text


class TestMediaLists:
    @pytest.mark.asyncio
    async def test_public_gallery_member_lists_only_known_galleries(
        self, client: AsyncClient, world: World, test_user_4: User
    ):
        response = await client.get(
            "/api/media/",
            params={"legacy_id": str(world.public.id)},
            headers=create_auth_headers_for_user(test_user_4),
        )
        assert response.status_code == 200
        assert _names(_by_id(response.json(), world.photo)) == [PUBLIC_NAME]
        assert PRIVATE_NAME not in response.text
        assert str(world.private.id) not in response.text

    @pytest.mark.asyncio
    async def test_member_of_both_lists_both(
        self, client: AsyncClient, world: World, test_user_2: User
    ):
        response = await client.get(
            "/api/media/",
            params={"legacy_id": str(world.public.id)},
            headers=create_auth_headers_for_user(test_user_2),
        )
        assert _names(_by_id(response.json(), world.photo)) == [
            PRIVATE_NAME,
            PUBLIC_NAME,
        ]

    @pytest.mark.asyncio
    async def test_listing_through_the_private_gallery_keeps_it(
        self, client: AsyncClient, world: World, test_user_2: User
    ):
        response = await client.get(
            "/api/media/",
            params={"legacy_id": str(world.private.id)},
            headers=create_auth_headers_for_user(test_user_2),
        )
        assert response.status_code == 200
        assert PRIVATE_NAME in _names(_by_id(response.json(), world.photo))

    @pytest.mark.asyncio
    async def test_owner_lists_only_galleries_they_may_still_know(
        self, client: AsyncClient, world: World, test_user_4: User
    ):
        response = await client.get(
            "/api/media/", headers=create_auth_headers_for_user(test_user_4)
        )
        assert response.status_code == 200
        assert _names(_by_id(response.json(), world.lone_photo)) == [PUBLIC_NAME]
        assert PRIVATE_NAME not in response.text
        assert str(world.private.id) not in response.text

    @pytest.mark.asyncio
    async def test_owner_member_of_both_lists_both(
        self, client: AsyncClient, world: World, test_user: User
    ):
        response = await client.get(
            "/api/media/", headers=create_auth_headers_for_user(test_user)
        )
        assert _names(_by_id(response.json(), world.photo)) == [
            PRIVATE_NAME,
            PUBLIC_NAME,
        ]


async def _favorite(client: AsyncClient, user: User, media: Media) -> None:
    response = await client.post(
        "/api/favorites",
        json={"entity_type": "media", "entity_id": str(media.id)},
        headers=create_auth_headers_for_user(user),
    )
    assert response.status_code == 200, response.text
    assert response.json()["favorited"] is True


async def _favorite_media_entity(
    client: AsyncClient, user: User, media: Media
) -> tuple[dict[str, Any], str]:
    """``media``'s entry in ``user``'s favorites, and the raw list."""
    headers = create_auth_headers_for_user(user)
    response = await client.get(
        "/api/favorites", params={"entity_type": "media"}, headers=headers
    )
    assert response.status_code == 200, response.text
    item = next(
        item for item in response.json()["items"] if item["entity_id"] == str(media.id)
    )
    return item["entity"], response.text


async def _drop_public_gallery(db: AsyncSession, world: World) -> None:
    """Leave ``photo`` in the private gallery only (still readable via the story)."""
    await db.execute(
        MediaLegacy.__table__.delete().where(
            MediaLegacy.media_id == world.photo.id,
            MediaLegacy.legacy_id == world.public.id,
        )
    )
    await db.commit()


class TestFavorites:
    @pytest.mark.asyncio
    async def test_non_member_routes_through_the_public_gallery(
        self, client: AsyncClient, world: World, test_user_3: User
    ):
        await _favorite(client, test_user_3, world.photo)
        entity, text = await _favorite_media_entity(client, test_user_3, world.photo)
        assert entity["legacy_id"] == str(world.public.id)
        assert str(world.private.id) not in text

    @pytest.mark.asyncio
    async def test_non_member_gets_no_gallery_when_none_is_known(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        world: World,
        test_user_3: User,
    ):
        await _favorite(client, test_user_3, world.photo)
        await _drop_public_gallery(db_session, world)
        entity, text = await _favorite_media_entity(client, test_user_3, world.photo)
        # Still listed (readable through the public story), but unrouted.
        assert entity["filename"] == "photo.jpg"
        assert entity["legacy_id"] is None
        assert str(world.private.id) not in text

    @pytest.mark.asyncio
    async def test_member_of_the_private_gallery_still_routes_through_it(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        world: World,
        test_user_2: User,
    ):
        await _favorite(client, test_user_2, world.photo)
        entity, _ = await _favorite_media_entity(client, test_user_2, world.photo)
        assert entity["legacy_id"] == str(world.private.id)

        await _drop_public_gallery(db_session, world)
        entity, _ = await _favorite_media_entity(client, test_user_2, world.photo)
        assert entity["legacy_id"] == str(world.private.id)


class TestActivityEnrichment:
    @pytest.mark.asyncio
    async def test_non_member_gets_a_known_gallery_or_none(
        self,
        db_session: AsyncSession,
        world: World,
        test_user_3: User,
    ):
        key = ("media", world.photo.id)
        entity = (await enrich_entities(db_session, [key], viewer_id=test_user_3.id))[
            key
        ]
        # The primary gallery is private: the public secondary one stands in.
        assert entity["legacy_id"] == str(world.public.id)

        await _drop_public_gallery(db_session, world)
        entity = (await enrich_entities(db_session, [key], viewer_id=test_user_3.id))[
            key
        ]
        assert entity["legacy_id"] is None

    @pytest.mark.asyncio
    async def test_member_gets_the_primary_gallery(
        self, db_session: AsyncSession, world: World, test_user_2: User
    ):
        key = ("media", world.photo.id)
        entity = (await enrich_entities(db_session, [key], viewer_id=test_user_2.id))[
            key
        ]
        assert entity["legacy_id"] == str(world.private.id)


class TestKnownNames:
    @pytest.mark.asyncio
    async def test_anonymous_viewer_knows_only_the_public_gallery(
        self, db_session: AsyncSession, world: World
    ):
        # Media routes require sign-in; the helper still answers for no viewer.
        names = await _known_legacy_names(
            db_session, [world.private.id, world.public.id], None
        )
        assert names == {world.public.id: PUBLIC_NAME}


class TestQueryCount:
    @pytest.mark.asyncio
    async def test_list_query_count_is_the_same_for_one_and_five_items(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        test_user_4: User,
    ):
        public = await _legacy(db_session, test_user, "Counted Open", "public")
        private = await _legacy(db_session, test_user, "Counted Hidden", "private")
        db_session.add(
            LegacyMember(legacy_id=public.id, user_id=test_user_4.id, role="advocate")
        )
        await db_session.commit()
        engine = db_session.bind.sync_engine  # type: ignore[union-attr]
        member = create_auth_headers_for_user(test_user_4)

        async def count(params: dict[str, str]) -> int:
            statements: list[str] = []

            def _count(*args: Any) -> None:
                statements.append(args[2])

            event.listen(engine, "before_cursor_execute", _count)
            try:
                response = await client.get(
                    "/api/media/", params=params, headers=member
                )
            finally:
                event.remove(engine, "before_cursor_execute", _count)
            assert response.status_code == 200
            assert "Counted Hidden" not in response.text
            return len(statements)

        async def counts() -> tuple[int, int]:
            by_legacy = await count({"legacy_id": str(public.id)})
            mine = await count({})
            return by_legacy, mine

        await _photo(db_session, test_user, private, public)
        await _photo(db_session, test_user_4, private, public)
        await db_session.commit()
        one = await counts()
        for _ in range(4):
            await _photo(db_session, test_user, private, public)
            await _photo(db_session, test_user_4, private, public)
        await db_session.commit()
        five = await counts()
        assert five == one
