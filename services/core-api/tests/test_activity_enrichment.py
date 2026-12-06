"""Tests for activity entity enrichment."""

from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.models.legacy import Legacy, LegacyMember
from app.models.story import Story
from app.models.associations import StoryLegacy
from app.models.story_version import StoryVersion
from app.models.person import Person
from app.models.user import User
from app.services.activity import enrich_entities


@pytest_asyncio.fixture
async def enrichment_user(db_session: AsyncSession) -> User:
    """Create a user for enrichment tests."""
    user = User(
        email="enrich@example.com",
        google_id="google_enrich_123",
        provider="google",
        provider_id="google_enrich_123",
        name="Enrichment User",
        username="enrich-user-0001",
        avatar_url="https://example.com/enrich.jpg",
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest_asyncio.fixture
async def enrichment_legacy(db_session: AsyncSession, enrichment_user: User) -> Legacy:
    """Create a legacy for enrichment tests."""
    person = Person(canonical_name="Enrichment Legacy")
    db_session.add(person)
    await db_session.flush()

    legacy = Legacy(
        name="Enrichment Legacy",
        biography="A test legacy for enrichment",
        birth_date=None,
        death_date=None,
        visibility="public",
        created_by=enrichment_user.id,
        person_id=person.id,
    )
    db_session.add(legacy)
    await db_session.flush()

    member = LegacyMember(
        legacy_id=legacy.id,
        user_id=enrichment_user.id,
        role="creator",
    )
    db_session.add(member)
    await db_session.commit()
    await db_session.refresh(legacy)
    return legacy


@pytest_asyncio.fixture
async def enrichment_story(
    db_session: AsyncSession, enrichment_user: User, enrichment_legacy: Legacy
) -> Story:
    """Create a story for enrichment tests."""
    story = Story(
        author_id=enrichment_user.id,
        title="Enrichment Story",
        content="Content for enrichment testing.",
        visibility="public",
    )
    db_session.add(story)
    await db_session.flush()

    sl = StoryLegacy(
        story_id=story.id,
        legacy_id=enrichment_legacy.id,
        role="primary",
        position=0,
    )
    db_session.add(sl)

    version = StoryVersion(
        story_id=story.id,
        version_number=1,
        title=story.title,
        content=story.content,
        status="active",
        source="manual_edit",
        change_summary="Initial version",
        created_by=enrichment_user.id,
    )
    db_session.add(version)
    await db_session.flush()
    story.active_version_id = version.id
    await db_session.commit()
    await db_session.refresh(story)
    return story


async def _tell(db: AsyncSession, story: Story, name: str) -> Person:
    """Name a person without an account as the story's teller."""
    person = Person(canonical_name=name)
    db.add(person)
    await db.flush()
    story.teller_person_id = person.id
    story.teller_confirmation = "knows"
    story.teller_confirmed_by = story.author_id
    await db.commit()
    return person


class TestEnrichEntities:
    @pytest.mark.asyncio
    async def test_enriches_legacy(
        self, db_session: AsyncSession, enrichment_legacy: Legacy
    ):
        result = await enrich_entities(
            db=db_session,
            items=[("legacy", enrichment_legacy.id)],
            viewer_id=None,
        )
        entity = result.get(("legacy", enrichment_legacy.id))
        assert entity is not None
        assert entity["name"] == "Enrichment Legacy"
        assert entity["visibility"] == "public"

    @pytest.mark.asyncio
    async def test_enriches_story(
        self,
        db_session: AsyncSession,
        enrichment_story: Story,
        enrichment_legacy: Legacy,
        enrichment_user: User,
    ):
        result = await enrich_entities(
            db=db_session,
            items=[("story", enrichment_story.id)],
            viewer_id=enrichment_user.id,
        )
        entity = result.get(("story", enrichment_story.id))
        assert entity is not None
        assert entity["title"] == "Enrichment Story"
        assert entity["legacy_id"] == str(enrichment_legacy.id)
        assert entity["author_id"] == enrichment_user.id

    @pytest.mark.asyncio
    async def test_story_without_teller_has_none(
        self,
        db_session: AsyncSession,
        enrichment_story: Story,
        enrichment_user: User,
    ):
        result = await enrich_entities(
            db=db_session,
            items=[("story", enrichment_story.id)],
            viewer_id=enrichment_user.id,
        )
        assert result[("story", enrichment_story.id)]["teller"] is None

    @pytest.mark.asyncio
    async def test_story_teller_with_confirmation_for_author_only(
        self,
        db_session: AsyncSession,
        enrichment_story: Story,
        enrichment_user: User,
    ):
        rose = await _tell(db_session, enrichment_story, "Rose Walsh")
        other = User(
            email="enrich-other@example.com",
            google_id="google_enrich_other",
            provider="google",
            provider_id="google_enrich_other",
            name="Other Viewer",
            username="enrich-other-0001",
        )
        db_session.add(other)
        await db_session.commit()

        as_author = await enrich_entities(
            db=db_session,
            items=[("story", enrichment_story.id)],
            viewer_id=enrichment_user.id,
        )
        teller = as_author[("story", enrichment_story.id)]["teller"]
        assert teller is not None
        assert teller.person_id == rose.id
        assert teller.kind == "person"
        assert teller.name == "Rose Walsh"
        assert teller.confirmation == "knows"

        as_other = await enrich_entities(
            db=db_session,
            items=[("story", enrichment_story.id)],
            viewer_id=other.id,
        )
        teller = as_other[("story", enrichment_story.id)]["teller"]
        assert teller is not None
        assert teller.name == "Rose Walsh"
        assert teller.confirmation is None
        assert teller.confirmed_by is None

    @pytest.mark.asyncio
    async def test_tellers_load_in_a_fixed_number_of_queries(
        self,
        db_engine: AsyncEngine,
        db_session: AsyncSession,
        enrichment_story: Story,
        enrichment_user: User,
    ):
        """Loading tellers adds one query per build, not one per story."""
        await _tell(db_session, enrichment_story, "Rose Walsh")
        more = [
            Story(
                author_id=enrichment_user.id,
                title=f"Story {i}",
                content="Body",
                visibility="public",
            )
            for i in range(4)
        ]
        db_session.add_all(more)
        await db_session.commit()
        for i, story in enumerate(more):
            await _tell(db_session, story, f"Teller {i}")

        async def queries_for(stories: list[Story]) -> int:
            count = 0

            def _count(*_args: object, **_kwargs: object) -> None:
                nonlocal count
                count += 1

            event.listen(db_engine.sync_engine, "before_cursor_execute", _count)
            try:
                result = await enrich_entities(
                    db=db_session,
                    items=[("story", s.id) for s in stories],
                    viewer_id=enrichment_user.id,
                )
            finally:
                event.remove(db_engine.sync_engine, "before_cursor_execute", _count)
            assert all(result[("story", s.id)]["teller"] for s in stories)
            return count

        assert await queries_for([enrichment_story]) == await queries_for(
            [enrichment_story, *more]
        )

    @pytest.mark.asyncio
    async def test_returns_none_for_deleted_entity(self, db_session: AsyncSession):
        result = await enrich_entities(
            db=db_session,
            items=[("legacy", uuid4())],
            viewer_id=None,
        )
        assert len(result) == 0

    @pytest.mark.asyncio
    async def test_handles_empty_input(self, db_session: AsyncSession):
        result = await enrich_entities(db=db_session, items=[], viewer_id=None)
        assert result == {}
