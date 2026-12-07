"""A story's legacies are listed only as far as the viewer may know them.

A story can belong to a public legacy and a private one. Reading it (lists,
detail, the activity feed, a profile, a teller notice) names only the legacies
the viewer may know (``legacy_known_to``: public, or one they are an active
member of; public only when anonymous), so it never tells a reader the name or
id of a private legacy they are not a member of. Members keep seeing every
legacy they belong to.
"""

from dataclasses import dataclass
from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.associations import StoryLegacy
from app.models.legacy import Legacy, LegacyMember
from app.models.notification import Notification
from app.models.person import Person
from app.models.story import Story
from app.models.user import User
from app.services.activity import enrich_entities
from app.services.profile_queries import _list_profile_stories
from app.services.teller import STORY_TELLER_NAMED, notify_named_tellers
from tests.conftest import create_auth_headers_for_user

PUBLIC_NAME = "Open Legacy"
PRIVATE_NAME = "Hidden Legacy"


@dataclass
class World:
    public: Legacy
    private: Legacy
    # test_user: creator of both. test_user_2: admirer of both.
    # test_user_3: member of neither. test_user_4: advocate of the public one.
    story: Story  # by test_user: private legacy primary, public secondary
    lone_story: Story  # by test_user_4, who is not a member of the private one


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


async def _story(
    db: AsyncSession, author: User, primary: Legacy, secondary: Legacy, title: str
) -> Story:
    story = Story(
        author_id=author.id,
        title=title,
        content="Some words.",
        visibility="public",
        status="published",
    )
    db.add(story)
    await db.flush()
    db.add(
        StoryLegacy(story_id=story.id, legacy_id=primary.id, role="primary", position=0)
    )
    db.add(
        StoryLegacy(
            story_id=story.id, legacy_id=secondary.id, role="secondary", position=1
        )
    )
    return story


@pytest_asyncio.fixture
async def world(
    db_session: AsyncSession,
    test_user: User,
    test_user_2: User,
    test_user_3: User,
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
    story = await _story(db_session, test_user, private, public, "Shared memory")
    # As if test_user_4 wrote it while a member of the private legacy, then left.
    lone_story = await _story(db_session, test_user_4, private, public, "Lone memory")
    await db_session.commit()
    return World(public, private, story, lone_story)


def _names(item: dict[str, Any]) -> list[str]:
    return [entry["legacy_name"] for entry in item["legacies"]]


def _by_id(items: list[dict[str, Any]], story: Story) -> dict[str, Any]:
    return next(item for item in items if item["id"] == str(story.id))


class TestStoryLists:
    @pytest.mark.asyncio
    async def test_anonymous_public_list_names_only_the_public_legacy(
        self, client: AsyncClient, world: World
    ):
        response = await client.get(
            "/api/stories/public", params={"legacy_id": str(world.public.id)}
        )
        assert response.status_code == 200
        item = _by_id(response.json(), world.story)
        assert item["legacies"] == [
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
    async def test_signed_in_non_member_sees_only_the_public_legacy(
        self, client: AsyncClient, world: World, test_user_3: User
    ):
        response = await client.get(
            "/api/stories/",
            params={"legacy_id": str(world.public.id)},
            headers=create_auth_headers_for_user(test_user_3),
        )
        assert response.status_code == 200
        assert _names(_by_id(response.json(), world.story)) == [PUBLIC_NAME]
        assert PRIVATE_NAME not in response.text
        assert str(world.private.id) not in response.text

    @pytest.mark.asyncio
    async def test_member_of_both_sees_both(
        self, client: AsyncClient, world: World, test_user_2: User
    ):
        headers = create_auth_headers_for_user(test_user_2)
        by_legacy = await client.get(
            "/api/stories/", params={"legacy_id": str(world.public.id)}, headers=headers
        )
        assert _names(_by_id(by_legacy.json(), world.story)) == [
            PRIVATE_NAME,
            PUBLIC_NAME,
        ]

        shared = await client.get(
            "/api/stories/", params={"scope": "shared"}, headers=headers
        )
        assert _names(_by_id(shared.json()["items"], world.story)) == [
            PRIVATE_NAME,
            PUBLIC_NAME,
        ]

        detail = await client.get(f"/api/stories/{world.story.id}", headers=headers)
        assert _names(detail.json()) == [PRIVATE_NAME, PUBLIC_NAME]

    @pytest.mark.asyncio
    async def test_listing_through_the_private_legacy_keeps_it_for_a_member(
        self, client: AsyncClient, world: World, test_user_2: User
    ):
        response = await client.get(
            "/api/stories/",
            params={"legacy_id": str(world.private.id)},
            headers=create_auth_headers_for_user(test_user_2),
        )
        assert PRIVATE_NAME in _names(_by_id(response.json(), world.story))

    @pytest.mark.asyncio
    async def test_author_sees_only_the_legacies_they_belong_to(
        self, client: AsyncClient, world: World, test_user_4: User
    ):
        headers = create_auth_headers_for_user(test_user_4)
        mine = await client.get(
            "/api/stories/", params={"scope": "mine"}, headers=headers
        )
        assert _names(_by_id(mine.json()["items"], world.lone_story)) == [PUBLIC_NAME]

        detail = await client.get(
            f"/api/stories/{world.lone_story.id}", headers=headers
        )
        assert _names(detail.json()) == [PUBLIC_NAME]

        updated = await client.put(
            f"/api/stories/{world.lone_story.id}",
            json={"title": "Renamed memory"},
            headers=headers,
        )
        assert updated.status_code == 200
        assert _names(updated.json()) == [PUBLIC_NAME]
        assert PRIVATE_NAME not in updated.text


class TestStoryDetail:
    @pytest.mark.asyncio
    async def test_detail_read_through_a_public_legacy(
        self, client: AsyncClient, world: World, test_user_3: User
    ):
        response = await client.get(
            f"/api/stories/{world.story.id}",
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


class TestQueryCount:
    @pytest.mark.asyncio
    async def test_list_query_count_is_the_same_for_one_and_five_stories(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        test_user_3: User,
    ):
        public = await _legacy(db_session, test_user, "Counted Open", "public")
        private = await _legacy(db_session, test_user, "Counted Hidden", "private")
        await db_session.commit()
        engine = db_session.bind.sync_engine  # type: ignore[union-attr]
        outsider = create_auth_headers_for_user(test_user_3)

        async def count(path: str, params: dict[str, str], **kwargs: Any) -> int:
            statements: list[str] = []

            def _count(*args: Any) -> None:
                statements.append(args[2])

            event.listen(engine, "before_cursor_execute", _count)
            try:
                response = await client.get(path, params=params, **kwargs)
            finally:
                event.remove(engine, "before_cursor_execute", _count)
            assert response.status_code == 200
            assert PRIVATE_NAME not in response.text
            assert "Counted Hidden" not in response.text
            return len(statements)

        async def counts() -> tuple[int, int]:
            anonymous = await count(
                "/api/stories/public", {"legacy_id": str(public.id)}
            )
            signed_in = await count(
                "/api/stories/", {"legacy_id": str(public.id)}, headers=outsider
            )
            return anonymous, signed_in

        await _story(db_session, test_user, private, public, "Story 0")
        await db_session.commit()
        one = await counts()
        for index in range(1, 5):
            await _story(db_session, test_user, private, public, f"Story {index}")
        await db_session.commit()
        five = await counts()
        assert five == one


class TestOtherSurfaces:
    @pytest.mark.asyncio
    async def test_activity_enrichment_names_a_known_legacy(
        self,
        db_session: AsyncSession,
        world: World,
        test_user_2: User,
        test_user_3: User,
    ):
        key = ("story", world.story.id)
        outsider = (await enrich_entities(db_session, [key], viewer_id=test_user_3.id))[
            key
        ]
        assert outsider["legacy_id"] == str(world.public.id)
        assert outsider["legacy_name"] == PUBLIC_NAME

        member = (await enrich_entities(db_session, [key], viewer_id=test_user_2.id))[
            key
        ]
        assert member["legacy_id"] == str(world.private.id)
        assert member["legacy_name"] == PRIVATE_NAME

    @pytest.mark.asyncio
    async def test_activity_enrichment_names_nothing_when_no_legacy_is_known(
        self, db_session: AsyncSession, world: World, test_user_3: User
    ):
        await db_session.execute(
            StoryLegacy.__table__.delete().where(
                StoryLegacy.story_id == world.story.id,
                StoryLegacy.legacy_id == world.public.id,
            )
        )
        await db_session.commit()
        key = ("story", world.story.id)
        entity = (await enrich_entities(db_session, [key], viewer_id=test_user_3.id))[
            key
        ]
        assert entity["legacy_id"] is None
        assert entity["legacy_name"] is None

    @pytest.mark.asyncio
    async def test_profile_story_card_names_only_a_known_legacy(
        self,
        db_session: AsyncSession,
        world: World,
        test_user: User,
        test_user_2: User,
        test_user_3: User,
    ):
        async def names(viewer: User | None) -> list[str | None]:
            cards = await _list_profile_stories(
                db_session,
                test_user.id,
                viewer.id if viewer else None,
                include_non_public=False,
            )
            return [card.legacy_name for card in cards]

        assert await names(None) == [None]
        assert await names(test_user_3) == [None]
        assert await names(test_user_2) == [PRIVATE_NAME]

    @pytest.mark.asyncio
    async def test_teller_notice_links_through_a_legacy_the_member_knows(
        self, db_session: AsyncSession, world: World, test_user_3: User
    ):
        person = Person(
            canonical_name=test_user_3.name,
            user_id=test_user_3.id,
            created_by_user_id=world.story.author_id,
        )
        db_session.add(person)
        await db_session.flush()
        world.story.teller_person_id = person.id
        await db_session.commit()

        assert await notify_named_tellers(db_session, story_ids=[world.story.id]) == 1
        notice = (
            await db_session.execute(
                select(Notification).where(
                    Notification.type == STORY_TELLER_NAMED,
                    Notification.user_id == test_user_3.id,
                )
            )
        ).scalar_one()
        assert notice.link == f"/legacy/{world.public.id}/story/{world.story.id}"
