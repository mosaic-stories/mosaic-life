"""Lists never show what the viewer may not read.

- A profile's legacy cards list only legacies the viewer may know
  (``legacy_known_to``) and never a pending membership.
- Favorites and activity (personal feed, recents, enriched recents, social
  feed) drop a story the viewer can no longer read, or a legacy they may no
  longer know, once a membership is removed or a visibility narrowed. The
  favorite row is kept, so the entry returns with access.
"""

from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, event, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.activity import UserActivity
from app.models.associations import StoryLegacy
from app.models.favorite import UserFavorite
from app.models.legacy import Legacy, LegacyMember
from app.models.person import Person
from app.models.profile_settings import ProfileSettings
from app.models.story import Story
from app.models.user import User
from tests.conftest import create_auth_headers_for_user

SECRET_TITLE = "Grandma's secret recipe"
SECRET_LEGACY = "Closed Circle"


async def _legacy(
    db: AsyncSession, creator: User, name: str, visibility: str
) -> Legacy:
    person = Person(canonical_name=name)
    db.add(person)
    await db.flush()
    legacy = Legacy(
        name=name,
        created_by=creator.id,
        visibility=visibility,
        person_id=person.id,
        biography=f"About {name}",
    )
    db.add(legacy)
    await db.flush()
    db.add(LegacyMember(legacy_id=legacy.id, user_id=creator.id, role="creator"))
    return legacy


async def _story(
    db: AsyncSession, author: User, legacy: Legacy, title: str, visibility: str
) -> Story:
    story = Story(
        author_id=author.id,
        title=title,
        content=f"{title}: the words.",
        visibility=visibility,
        status="published",
    )
    db.add(story)
    await db.flush()
    db.add(
        StoryLegacy(story_id=story.id, legacy_id=legacy.id, role="primary", position=0)
    )
    return story


def _activity(
    user: User, action: str, entity_type: str, entity: Story | Legacy, minutes: int
) -> UserActivity:
    title = entity.title if isinstance(entity, Story) else entity.name
    key = "title" if isinstance(entity, Story) else "name"
    return UserActivity(
        user_id=user.id,
        action=action,
        entity_type=entity_type,
        entity_id=entity.id,
        metadata_={key: title},
        created_at=datetime.now(timezone.utc) - timedelta(minutes=minutes),
    )


async def _count_queries(
    db: AsyncSession, call: Callable[[], Awaitable[Any]]
) -> tuple[int, Any]:
    engine = db.bind.sync_engine  # type: ignore[union-attr]
    statements: list[str] = []

    def _count(*args: Any) -> None:
        statements.append(args[2])

    event.listen(engine, "before_cursor_execute", _count)
    try:
        result = await call()
    finally:
        event.remove(engine, "before_cursor_execute", _count)
    return len(statements), result


# ---------------------------------------------------------------------------
# Profile legacy cards
# ---------------------------------------------------------------------------


class TestProfileLegacies:
    @pytest.mark.asyncio
    async def test_cards_follow_what_the_viewer_may_know(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_user_3: User,
        test_user_4: User,
    ) -> None:
        owner, member, outsider, other = (
            test_user,
            test_user_2,
            test_user_3,
            test_user_4,
        )
        db_session.add(ProfileSettings(user_id=owner.id, visibility_legacies="public"))
        await _legacy(db_session, owner, "Open Garden", "public")
        closed = await _legacy(db_session, owner, SECRET_LEGACY, "private")
        db_session.add(
            LegacyMember(legacy_id=closed.id, user_id=member.id, role="admirer")
        )
        # The owner has asked to join two legacies of someone else.
        requested_private = await _legacy(db_session, other, "Asked Private", "private")
        requested_public = await _legacy(db_session, other, "Asked Public", "public")
        for legacy in (requested_private, requested_public):
            db_session.add(
                LegacyMember(legacy_id=legacy.id, user_id=owner.id, role="pending")
            )
        await db_session.commit()

        async def names(viewer: User | None) -> list[str]:
            headers = create_auth_headers_for_user(viewer) if viewer else {}
            response = await client.get(f"/api/users/{owner.username}", headers=headers)
            assert response.status_code == 200
            return sorted(card["name"] for card in response.json()["legacies"])

        assert await names(None) == ["Open Garden"]
        assert await names(outsider) == ["Open Garden"]
        assert await names(member) == ["Closed Circle", "Open Garden"]
        # The pending requests are not memberships, even to their legacy's creator.
        assert await names(other) == ["Open Garden"]
        assert await names(owner) == ["Closed Circle", "Open Garden"]

    @pytest.mark.asyncio
    async def test_query_count_is_the_same_for_one_and_five_legacies(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        test_user_3: User,
    ) -> None:
        db_session.add(
            ProfileSettings(user_id=test_user.id, visibility_legacies="public")
        )
        await _legacy(db_session, test_user, "Counted 0", "public")
        await db_session.commit()
        headers = create_auth_headers_for_user(test_user_3)

        async def fetch() -> Any:
            response = await client.get(
                f"/api/users/{test_user.username}", headers=headers
            )
            assert response.status_code == 200
            return response.json()

        one, body = await _count_queries(db_session, fetch)
        assert len(body["legacies"]) == 1
        for index in range(1, 5):
            await _legacy(db_session, test_user, f"Counted {index}", "public")
        await _legacy(db_session, test_user, "Counted hidden", "private")
        await db_session.commit()
        five, body = await _count_queries(db_session, fetch)
        assert len(body["legacies"]) == 5
        assert five == one


# ---------------------------------------------------------------------------
# Favorites and activity after access is lost
# ---------------------------------------------------------------------------


async def _lists(client: AsyncClient, viewer: User) -> dict[str, Any]:
    headers = create_auth_headers_for_user(viewer)
    out: dict[str, Any] = {}
    for name, path in (
        ("favorites", "/api/favorites"),
        ("feed", "/api/activity"),
        ("recent", "/api/activity/recent"),
        ("enriched", "/api/activity/recent/enriched"),
        ("social", "/api/activity/feed"),
    ):
        response = await client.get(path, headers=headers)
        assert response.status_code == 200, (name, response.text)
        out[name] = response
    return out


def _ids(response: Any) -> set[str]:
    return {item["entity_id"] for item in response.json()["items"]}


class TestLostAccess:
    @pytest.mark.asyncio
    async def test_removed_member_no_longer_sees_the_story_or_legacy(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
    ) -> None:
        author, member = test_user, test_user_2
        closed = await _legacy(db_session, author, SECRET_LEGACY, "private")
        db_session.add(
            LegacyMember(legacy_id=closed.id, user_id=member.id, role="admirer")
        )
        story = await _story(db_session, author, closed, SECRET_TITLE, "private")
        db_session.add_all(
            [
                UserFavorite(
                    user_id=member.id, entity_type="story", entity_id=story.id
                ),
                UserFavorite(
                    user_id=member.id, entity_type="legacy", entity_id=closed.id
                ),
                _activity(member, "viewed", "story", story, 3),
                _activity(member, "favorited", "story", story, 2),
                _activity(member, "viewed", "legacy", closed, 1),
                _activity(author, "created", "story", story, 4),
            ]
        )
        await db_session.commit()
        wanted = {str(story.id), str(closed.id)}

        before = await _lists(client, member)
        assert _ids(before["favorites"]) == wanted
        assert before["favorites"].json()["total"] == 2
        assert _ids(before["feed"]) == wanted
        assert _ids(before["recent"]) == wanted
        assert _ids(before["enriched"]) == wanted
        assert str(story.id) in _ids(before["social"])

        await db_session.execute(
            delete(LegacyMember).where(
                LegacyMember.legacy_id == closed.id,
                LegacyMember.user_id == member.id,
            )
        )
        await db_session.commit()

        after = await _lists(client, member)
        for name, response in after.items():
            assert response.json()["items"] == [], name
            assert SECRET_TITLE not in response.text, name
            assert SECRET_LEGACY not in response.text, name
        assert after["favorites"].json()["total"] == 0
        # The favorites stay, so the entries return with access.
        kept = await db_session.execute(
            select(func.count())
            .select_from(UserFavorite)
            .where(UserFavorite.user_id == member.id)
        )
        assert kept.scalar_one() == 2

        db_session.add(
            LegacyMember(legacy_id=closed.id, user_id=member.id, role="admirer")
        )
        await db_session.commit()
        again = await _lists(client, member)
        assert _ids(again["favorites"]) == wanted
        assert _ids(again["enriched"]) == wanted

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("visibility", "status"),
        [("private", "published"), ("personal", "published"), ("public", "draft")],
    )
    async def test_narrowed_story_drops_out_for_a_non_member(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        test_user_3: User,
        visibility: str,
        status: str,
    ) -> None:
        author, reader = test_user, test_user_3
        open_legacy = await _legacy(db_session, author, "Open Garden", "public")
        story = await _story(db_session, author, open_legacy, SECRET_TITLE, "public")
        db_session.add_all(
            [
                UserFavorite(
                    user_id=reader.id, entity_type="story", entity_id=story.id
                ),
                _activity(reader, "viewed", "story", story, 2),
                _activity(reader, "favorited", "story", story, 1),
            ]
        )
        await db_session.commit()

        before = await _lists(client, reader)
        for name in ("favorites", "feed", "recent", "enriched"):
            assert _ids(before[name]) == {str(story.id)}, name

        story.visibility = visibility
        story.status = status
        await db_session.commit()

        after = await _lists(client, reader)
        for name, response in after.items():
            assert response.json()["items"] == [], name
            assert SECRET_TITLE not in response.text, name

        # The author still reads their own story, draft or not.
        db_session.add(
            UserFavorite(user_id=author.id, entity_type="story", entity_id=story.id)
        )
        await db_session.commit()
        own = await _lists(client, author)
        assert _ids(own["favorites"]) == {str(story.id)}
        assert SECRET_TITLE in own["favorites"].text

    @pytest.mark.asyncio
    async def test_co_member_activity_on_an_unreadable_story_is_not_in_the_feed(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
    ) -> None:
        author, member = test_user, test_user_2
        shared = await _legacy(db_session, author, "Shared", "private")
        db_session.add(
            LegacyMember(legacy_id=shared.id, user_id=member.id, role="admirer")
        )
        readable = await _story(db_session, author, shared, "Open words", "private")
        personal = await _story(db_session, author, shared, SECRET_TITLE, "personal")
        draft = await _story(db_session, author, shared, "Unfinished", "private")
        draft.status = "draft"
        db_session.add_all(
            [
                _activity(author, "created", "story", readable, 3),
                _activity(author, "created", "story", personal, 2),
                _activity(author, "created", "story", draft, 1),
            ]
        )
        await db_session.commit()

        response = await client.get(
            "/api/activity/feed",
            params={"limit": 2},
            headers=create_auth_headers_for_user(member),
        )
        body = response.json()
        # Filtered before the limit: the one readable item, and no more pages.
        assert [item["entity_id"] for item in body["items"]] == [str(readable.id)]
        assert body["has_more"] is False
        assert SECRET_TITLE not in response.text
        assert "Unfinished" not in response.text

        author_view = await client.get(
            "/api/activity/feed", headers=create_auth_headers_for_user(author)
        )
        assert len(author_view.json()["items"]) == 3


class TestQueryCounts:
    @pytest.mark.asyncio
    async def test_favorites_and_recents_query_count_is_the_same_for_one_and_five(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
    ) -> None:
        author, member = test_user, test_user_2
        shared = await _legacy(db_session, author, "Shared", "private")
        db_session.add(
            LegacyMember(legacy_id=shared.id, user_id=member.id, role="admirer")
        )
        headers = create_auth_headers_for_user(member)

        async def add_story(index: int) -> None:
            story = await _story(
                db_session, author, shared, f"Story {index}", "private"
            )
            db_session.add_all(
                [
                    UserFavorite(
                        user_id=member.id, entity_type="story", entity_id=story.id
                    ),
                    _activity(member, "viewed", "story", story, 10 - index),
                    _activity(author, "created", "story", story, 20 - index),
                ]
            )
            await db_session.commit()

        async def counts() -> list[int]:
            out = []
            for path in ("/api/favorites", "/api/activity/recent/enriched"):

                async def fetch(path: str = path) -> Any:
                    return await client.get(path, headers=headers)

                count, response = await _count_queries(db_session, fetch)
                assert response.status_code == 200
                out.append(count)
            return out

        await add_story(0)
        one = await counts()
        for index in range(1, 5):
            await add_story(index)
        five = await counts()
        assert five == one
