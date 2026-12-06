"""Tests for social feed and enriched recent items API routes."""

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.associations import StoryLegacy
from app.models.legacy import Legacy, LegacyMember
from app.models.person import Person
from app.models.story import Story
from app.models.user import User
from app.services import activity as activity_service
from tests.conftest import create_auth_headers_for_user


@pytest_asyncio.fixture
async def feed_user(db_session: AsyncSession) -> User:
    """Create a user for feed tests."""
    user = User(
        email="feeduser@example.com",
        google_id="google_feeduser",
        provider="google",
        provider_id="google_feeduser",
        name="Feed User",
        username="feed-user-0001",
        avatar_url="https://example.com/feed.jpg",
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest_asyncio.fixture
async def feed_legacy(db_session: AsyncSession, feed_user: User) -> Legacy:
    """Create a legacy for feed tests."""
    person = Person(canonical_name="Feed Legacy")
    db_session.add(person)
    await db_session.flush()

    legacy = Legacy(
        name="Feed Legacy",
        biography="Test",
        visibility="public",
        created_by=feed_user.id,
        person_id=person.id,
    )
    db_session.add(legacy)
    await db_session.flush()

    db_session.add(
        LegacyMember(legacy_id=legacy.id, user_id=feed_user.id, role="creator")
    )
    await db_session.commit()
    await db_session.refresh(legacy)
    return legacy


class TestSocialFeedRoute:
    @pytest.mark.asyncio
    async def test_returns_feed(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        feed_user: User,
        feed_legacy: Legacy,
    ):
        headers = create_auth_headers_for_user(feed_user)
        await activity_service.record_activity(
            db=db_session,
            user_id=feed_user.id,
            action="created",
            entity_type="legacy",
            entity_id=feed_legacy.id,
            metadata={"name": "Feed Legacy"},
        )

        response = await client.get("/api/activity/feed", headers=headers)
        assert response.status_code == 200
        data = response.json()
        assert len(data["items"]) == 1
        assert data["items"][0]["actor"]["name"] == "Feed User"
        assert data["items"][0]["entity"]["name"] == "Feed Legacy"

    @pytest.mark.asyncio
    async def test_requires_auth(self, client: AsyncClient):
        response = await client.get("/api/activity/feed")
        assert response.status_code == 401


class TestEnrichedRecentRoute:
    @pytest.mark.asyncio
    async def test_returns_enriched_items(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        feed_user: User,
        feed_legacy: Legacy,
    ):
        headers = create_auth_headers_for_user(feed_user)
        await activity_service.record_activity(
            db=db_session,
            user_id=feed_user.id,
            action="viewed",
            entity_type="legacy",
            entity_id=feed_legacy.id,
        )

        response = await client.get(
            "/api/activity/recent/enriched?action=viewed&entity_type=legacy&limit=4",
            headers=headers,
        )
        assert response.status_code == 200
        data = response.json()
        assert len(data["items"]) == 1
        assert data["items"][0]["entity"]["name"] == "Feed Legacy"

    @pytest.mark.asyncio
    async def test_requires_auth(self, client: AsyncClient):
        response = await client.get("/api/activity/recent/enriched")
        assert response.status_code == 401


@pytest_asyncio.fixture
async def told_story(
    db_session: AsyncSession, feed_user: User, feed_legacy: Legacy
) -> Story:
    """A story in the feed legacy, told by Rose Walsh and added by the feed user."""
    rose = Person(canonical_name="Rose Walsh")
    db_session.add(rose)
    await db_session.flush()
    story = Story(
        author_id=feed_user.id,
        title="Told by Rose",
        content="Body",
        visibility="public",
        teller_person_id=rose.id,
        teller_confirmation="knows",
        teller_confirmed_by=feed_user.id,
    )
    db_session.add(story)
    await db_session.flush()
    db_session.add(
        StoryLegacy(
            story_id=story.id, legacy_id=feed_legacy.id, role="primary", position=0
        )
    )
    await db_session.commit()
    await db_session.refresh(story)
    return story


class TestStoryTellerInActivityPayloads:
    """Story entries carry ``teller`` for the byline (story-told-by 7.1)."""

    @pytest.mark.asyncio
    async def test_social_feed_story_carries_teller(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        feed_user: User,
        told_story: Story,
    ):
        await activity_service.record_activity(
            db=db_session,
            user_id=feed_user.id,
            action="created",
            entity_type="story",
            entity_id=told_story.id,
        )

        response = await client.get(
            "/api/activity/feed", headers=create_auth_headers_for_user(feed_user)
        )
        assert response.status_code == 200
        [item] = response.json()["items"]
        teller = item["entity"]["teller"]
        assert teller["person_id"] == str(told_story.teller_person_id)
        assert teller["kind"] == "person"
        assert teller["name"] == "Rose Walsh"
        assert teller["confirmation"] == "knows"
        assert item["entity"]["author_name"] == "Feed User"

    @pytest.mark.asyncio
    async def test_recently_viewed_story_carries_teller(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        feed_user: User,
        told_story: Story,
    ):
        await activity_service.record_activity(
            db=db_session,
            user_id=feed_user.id,
            action="viewed",
            entity_type="story",
            entity_id=told_story.id,
        )

        response = await client.get(
            "/api/activity/recent/enriched?action=viewed&entity_type=story&limit=5",
            headers=create_auth_headers_for_user(feed_user),
        )
        assert response.status_code == 200
        [item] = response.json()["items"]
        assert item["entity"]["teller"]["name"] == "Rose Walsh"
        assert item["entity"]["teller"]["kind"] == "person"

    @pytest.mark.asyncio
    async def test_story_without_teller_and_legacy_entries_carry_null(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        feed_user: User,
        feed_legacy: Legacy,
        told_story: Story,
    ):
        told_story.teller_person_id = None
        told_story.teller_confirmation = None
        told_story.teller_confirmed_by = None
        await db_session.commit()
        for entity_type, entity_id in (
            ("story", told_story.id),
            ("legacy", feed_legacy.id),
        ):
            await activity_service.record_activity(
                db=db_session,
                user_id=feed_user.id,
                action="viewed",
                entity_type=entity_type,
                entity_id=entity_id,
            )

        response = await client.get(
            "/api/activity/recent/enriched?action=viewed&limit=5",
            headers=create_auth_headers_for_user(feed_user),
        )
        assert response.status_code == 200
        items = response.json()["items"]
        assert {i["entity_type"] for i in items} == {"story", "legacy"}
        assert all(i["entity"]["teller"] is None for i in items)
