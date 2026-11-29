"""Unit tests for story service layer."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.associations import StoryLegacy
from app.models.legacy import Legacy, LegacyMember
from app.models.story import Story
from app.models.story_version import StoryVersion
from app.models.user import User
from app.schemas.associations import LegacyAssociationCreate
from app.schemas.story import StoryCreate, StoryUpdate
from app.services import story as story_service
from tests.world_tripwire import WorldTripwire

# Story writes must note a world change (see tests/world_tripwire.py).
pytestmark = pytest.mark.usefixtures("story_tripwire")


class TestCreateStory:
    """Tests for create_story function."""

    @pytest.mark.asyncio
    async def test_create_story_success(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
    ):
        """Test successful story creation."""
        data = StoryCreate(
            title="My First Story",
            content="# Heading\n\nThis is the story content.",
            visibility="private",
            legacies=[
                LegacyAssociationCreate(
                    legacy_id=test_legacy.id, role="primary", position=0
                )
            ],
        )

        story = await story_service.create_story(
            db=db_session,
            user_id=test_user.id,
            data=data,
        )

        assert story.title == "My First Story"
        assert len(story.legacies) >= 1
        assert story.legacies[0].legacy_id == test_legacy.id
        assert story.visibility == "private"

    @pytest.mark.asyncio
    async def test_create_story_requires_membership(
        self,
        db_session: AsyncSession,
        test_user_2: User,
        test_legacy: Legacy,
    ):
        """Test that creating story requires legacy membership."""
        data = StoryCreate(
            title="Unauthorized Story",
            content="Content",
            visibility="private",
            legacies=[
                LegacyAssociationCreate(
                    legacy_id=test_legacy.id, role="primary", position=0
                )
            ],
        )

        with pytest.raises(HTTPException) as exc:
            await story_service.create_story(
                db=db_session,
                user_id=test_user_2.id,
                data=data,
            )
        assert exc.value.status_code == 403

    @pytest.mark.asyncio
    async def test_create_story_derives_title_when_omitted(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
    ):
        """Omitting title derives one from the first line of content."""
        data = StoryCreate(
            content="I remember the lunch we had at the lake that summer.\n\nMore.",
            status="draft",
            legacies=[
                LegacyAssociationCreate(
                    legacy_id=test_legacy.id, role="primary", position=0
                )
            ],
        )

        story = await story_service.create_story(
            db=db_session,
            user_id=test_user.id,
            data=data,
        )

        assert story.title == "I remember the lunch we had at the lake that summer."

    @pytest.mark.asyncio
    async def test_create_story_blank_title_and_content_stores_empty(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
    ):
        """No title and no content stores an empty title, not a placeholder."""
        data = StoryCreate(
            content="",
            status="draft",
            legacies=[
                LegacyAssociationCreate(
                    legacy_id=test_legacy.id, role="primary", position=0
                )
            ],
        )

        story = await story_service.create_story(
            db=db_session,
            user_id=test_user.id,
            data=data,
        )

        assert story.title == ""


class TestListLegacyStories:
    """Tests for list_legacy_stories function with visibility filtering."""

    @pytest.mark.asyncio
    async def test_member_sees_public_and_private(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story_public: Story,
        test_story_private: Story,
        test_story_personal: Story,
    ):
        """Test member sees public + private + own personal stories."""
        stories = await story_service.list_legacy_stories(
            db=db_session,
            user_id=test_user.id,
            legacy_id=test_legacy.id,
        )

        # Should see all 3 stories (public, private, own personal)
        assert len(stories) == 3
        story_ids = {str(s.id) for s in stories}
        assert str(test_story_public.id) in story_ids
        assert str(test_story_private.id) in story_ids
        assert str(test_story_personal.id) in story_ids

    @pytest.mark.asyncio
    async def test_non_member_sees_only_public(
        self,
        db_session: AsyncSession,
        test_user_2: User,
        test_legacy: Legacy,
        test_story_public: Story,
        test_story_private: Story,
        test_story_personal: Story,
    ):
        """Test non-member sees only public stories."""
        stories = await story_service.list_legacy_stories(
            db=db_session,
            user_id=test_user_2.id,
            legacy_id=test_legacy.id,
        )

        # Should see only public story
        assert len(stories) == 1
        assert str(stories[0].id) == str(test_story_public.id)

    @pytest.mark.asyncio
    async def test_pending_member_sees_only_public(
        self,
        db_session: AsyncSession,
        test_user_2: User,
        test_legacy_with_pending: Legacy,
        story_tripwire: WorldTripwire,
    ):
        """Test pending member is treated as non-member."""
        story_tripwire.armed = False  # rows are seeded directly
        # Create a public story
        public_story = Story(
            author_id=test_user_2.id,
            title="Public Story",
            content="Content",
            visibility="public",
        )
        db_session.add(public_story)
        await db_session.flush()

        # Create association with legacy
        story_legacy_public = StoryLegacy(
            story_id=public_story.id,
            legacy_id=test_legacy_with_pending.id,
            role="primary",
            position=0,
        )
        db_session.add(story_legacy_public)
        await db_session.commit()

        # Create a private story
        private_story = Story(
            author_id=test_user_2.id,
            title="Private Story",
            content="Content",
            visibility="private",
        )
        db_session.add(private_story)
        await db_session.flush()

        # Create association with legacy
        story_legacy_private = StoryLegacy(
            story_id=private_story.id,
            legacy_id=test_legacy_with_pending.id,
            role="primary",
            position=0,
        )
        db_session.add(story_legacy_private)
        await db_session.commit()

        # Test that pending member (test_user_2) sees only public
        stories = await story_service.list_legacy_stories(
            db=db_session,
            user_id=test_user_2.id,
            legacy_id=test_legacy_with_pending.id,
        )

        assert len(stories) == 1
        assert str(stories[0].id) == str(public_story.id)


class TestGetStoryDetail:
    """Tests for get_story_detail function."""

    @pytest.mark.asyncio
    async def test_get_public_story_as_non_member(
        self,
        db_session: AsyncSession,
        test_user_2: User,
        test_story_public: Story,
    ):
        """Test getting public story as non-member."""
        story = await story_service.get_story_detail(
            db=db_session,
            user_id=test_user_2.id,
            story_id=test_story_public.id,
        )

        assert story.id == test_story_public.id
        assert story.title == test_story_public.title
        assert (
            "content" in str(story.content).lower()
            or story.content == test_story_public.content
        )

    @pytest.mark.asyncio
    async def test_get_private_story_as_member(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_story_private: Story,
    ):
        """Test getting private story as member."""
        story = await story_service.get_story_detail(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story_private.id,
        )

        assert story.id == test_story_private.id
        assert story.visibility == "private"

    @pytest.mark.asyncio
    async def test_get_private_story_as_non_member_denied(
        self,
        db_session: AsyncSession,
        test_user_2: User,
        test_story_private: Story,
    ):
        """Test getting private story as non-member is denied."""
        with pytest.raises(HTTPException) as exc:
            await story_service.get_story_detail(
                db=db_session,
                user_id=test_user_2.id,
                story_id=test_story_private.id,
            )
        assert exc.value.status_code == 403

    @pytest.mark.asyncio
    async def test_get_personal_story_as_author(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_story_personal: Story,
    ):
        """Test author can view their personal story."""
        story = await story_service.get_story_detail(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story_personal.id,
        )

        assert story.id == test_story_personal.id
        assert story.visibility == "personal"

    @pytest.mark.asyncio
    async def test_get_personal_story_by_others_denied(
        self,
        db_session: AsyncSession,
        test_user_2: User,
        test_story_personal: Story,
    ):
        """Test personal story cannot be viewed by others."""
        with pytest.raises(HTTPException) as exc:
            await story_service.get_story_detail(
                db=db_session,
                user_id=test_user_2.id,
                story_id=test_story_personal.id,
            )
        assert exc.value.status_code == 403


class TestUpdateStory:
    """Tests for update_story function."""

    @pytest.mark.asyncio
    async def test_update_story_success(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_story_public: Story,
    ):
        """Test successful story update by author."""
        data = StoryUpdate(
            title="Updated Title",
            content="Updated content",
            visibility="private",
        )

        story = await story_service.update_story(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story_public.id,
            data=data,
            background_tasks=BackgroundTasks(),
        )

        assert story.title == "Updated Title"
        assert story.visibility == "private"

    @pytest.mark.asyncio
    async def test_update_story_non_member_denied(
        self,
        db_session: AsyncSession,
        test_user_2: User,
        test_story_public: Story,
    ):
        """Test that non-members cannot update story."""
        data = StoryUpdate(title="Unauthorized Update")

        with pytest.raises(HTTPException) as exc:
            await story_service.update_story(
                db=db_session,
                user_id=test_user_2.id,
                story_id=test_story_public.id,
                data=data,
                background_tasks=BackgroundTasks(),
            )
        assert exc.value.status_code == 403
        assert "only the story author" in exc.value.detail.lower()

    @pytest.mark.asyncio
    async def test_update_story_admin_non_author_denied(
        self,
        db_session: AsyncSession,
        test_user_2: User,
        test_legacy: Legacy,
        test_story_public: Story,
    ):
        """Test admin member cannot update a story they did not author."""
        db_session.add(
            LegacyMember(
                legacy_id=test_legacy.id,
                user_id=test_user_2.id,
                role="admin",
            )
        )
        await db_session.flush()

        data = StoryUpdate(title="Admin Updated")
        with pytest.raises(HTTPException) as exc:
            await story_service.update_story(
                db=db_session,
                user_id=test_user_2.id,
                story_id=test_story_public.id,
                data=data,
                background_tasks=BackgroundTasks(),
            )

        assert exc.value.status_code == 403
        assert "only the story author" in exc.value.detail.lower()

    @pytest.mark.asyncio
    async def test_update_story_advocate_non_author_denied(
        self,
        db_session: AsyncSession,
        test_user_2: User,
        test_legacy: Legacy,
        test_story_private: Story,
        test_story_public: Story,
    ):
        """Test advocate cannot update stories they did not author."""
        db_session.add(
            LegacyMember(
                legacy_id=test_legacy.id,
                user_id=test_user_2.id,
                role="advocate",
            )
        )
        await db_session.flush()

        with pytest.raises(HTTPException) as private_exc:
            await story_service.update_story(
                db=db_session,
                user_id=test_user_2.id,
                story_id=test_story_private.id,
                data=StoryUpdate(title="Advocate Private Edit"),
                background_tasks=BackgroundTasks(),
            )
        assert private_exc.value.status_code == 403

        with pytest.raises(HTTPException) as public_exc:
            await story_service.update_story(
                db=db_session,
                user_id=test_user_2.id,
                story_id=test_story_public.id,
                data=StoryUpdate(title="Advocate Public Edit"),
                background_tasks=BackgroundTasks(),
            )
        assert public_exc.value.status_code == 403

    @pytest.mark.asyncio
    async def test_update_story_non_author_draft_not_found(
        self,
        db_session: AsyncSession,
        test_user_2: User,
        test_story_public: Story,
    ):
        """A non-author must not be able to detect a draft story's existence."""
        test_story_public.status = "draft"
        await db_session.commit()

        with pytest.raises(HTTPException) as exc:
            await story_service.update_story(
                db=db_session,
                user_id=test_user_2.id,
                story_id=test_story_public.id,
                data=StoryUpdate(title="Should Not Work"),
                background_tasks=BackgroundTasks(),
            )
        assert exc.value.status_code == 404

    @pytest.mark.asyncio
    async def test_update_partial_fields(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_story_public: Story,
    ):
        """Test updating only some fields."""
        original_content = test_story_public.content

        data = StoryUpdate(title="New Title Only")

        story = await story_service.update_story(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story_public.id,
            data=data,
            background_tasks=BackgroundTasks(),
        )

        assert story.title == "New Title Only"
        # Content should remain unchanged (verified by fetching from DB)
        from sqlalchemy import select

        result = await db_session.execute(
            select(Story).where(Story.id == test_story_public.id)
        )
        updated_story = result.scalar_one()
        assert updated_story.content == original_content

    @pytest.mark.asyncio
    async def test_update_blank_title_derives_from_content(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_story_public: Story,
    ):
        """Explicitly blanking the title re-derives it from content."""
        data = StoryUpdate(
            title="",
            content="A fresh opening line for this story.\n\nRest of it.",
        )

        story = await story_service.update_story(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story_public.id,
            data=data,
            background_tasks=BackgroundTasks(),
        )

        assert story.title == "A fresh opening line for this story."

    @pytest.mark.asyncio
    async def test_update_omitted_title_leaves_it_untouched(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_story_public: Story,
    ):
        """Omitting title in a partial update preserves the stored title."""
        original_title = test_story_public.title

        data = StoryUpdate(content="Only the content changes here.")

        story = await story_service.update_story(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story_public.id,
            data=data,
            background_tasks=BackgroundTasks(),
        )

        assert story.title == original_title

    @pytest.mark.asyncio
    async def test_update_accepts_empty_content(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_story_public: Story,
    ):
        """Autosave on a title-only draft must be able to PATCH content=""."""
        data = StoryUpdate(title="Draft in progress", content="")

        story = await story_service.update_story(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story_public.id,
            data=data,
            background_tasks=BackgroundTasks(),
        )

        assert story.title == "Draft in progress"

        result = await db_session.execute(
            select(Story).where(Story.id == test_story_public.id)
        )
        updated_story = result.scalar_one()
        assert updated_story.content == ""


class TestDeleteStory:
    """Tests for delete_story function."""

    @pytest.mark.asyncio
    async def test_delete_story_by_author(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_story_public: Story,
    ):
        """Test author can delete their story."""
        result = await story_service.delete_story(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story_public.id,
        )

        assert result["message"] == "Story deleted"

        # Verify story deleted
        from sqlalchemy import select

        check_result = await db_session.execute(
            select(Story).where(Story.id == test_story_public.id)
        )
        deleted_story = check_result.scalar_one_or_none()
        assert deleted_story is None

    @pytest.mark.asyncio
    async def test_delete_story_by_legacy_creator(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        story_tripwire: WorldTripwire,
    ):
        """Test legacy creator can delete any story in their legacy."""
        story_tripwire.armed = False  # rows are seeded directly
        # Create a story by user 2 (not creator)
        from app.models.legacy import LegacyMember

        # Add user_2 as member
        test_user_2_email = "user2@example.com"
        from app.models.user import User as UserModel

        user_2 = UserModel(
            email=test_user_2_email,
            google_id="google_user2",
            provider="google",
            provider_id="google_user2",
            name="User 2",
            username="user-2-0001",
        )
        db_session.add(user_2)
        await db_session.flush()

        member = LegacyMember(
            legacy_id=test_legacy.id,
            user_id=user_2.id,
            role="member",
        )
        db_session.add(member)
        await db_session.flush()

        # Create story by user_2
        story = Story(
            author_id=user_2.id,
            title="User 2 Story",
            content="Content",
            visibility="public",
        )
        db_session.add(story)
        await db_session.flush()

        # Create association with legacy
        story_legacy = StoryLegacy(
            story_id=story.id,
            legacy_id=test_legacy.id,
            role="primary",
            position=0,
        )
        db_session.add(story_legacy)
        await db_session.commit()
        await db_session.refresh(story)
        story_tripwire.armed = True

        # test_user (creator) should be able to delete it
        result = await story_service.delete_story(
            db=db_session,
            user_id=test_user.id,
            story_id=story.id,
        )

        assert result["message"] == "Story deleted"

    @pytest.mark.asyncio
    async def test_delete_story_by_non_author_non_creator_denied(
        self,
        db_session: AsyncSession,
        test_user_2: User,
        test_story_public: Story,
    ):
        """Test non-author, non-creator cannot delete story."""
        with pytest.raises(HTTPException) as exc:
            await story_service.delete_story(
                db=db_session,
                user_id=test_user_2.id,
                story_id=test_story_public.id,
            )
        assert exc.value.status_code == 403
        assert (
            "author" in exc.value.detail.lower()
            or "creator" in exc.value.detail.lower()
        )


class TestCreateStoryVersioning:
    """Tests for versioning integration in create_story."""

    @pytest.mark.asyncio
    async def test_create_story_creates_v1(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
    ):
        """Creating a story should also create version 1."""
        data = StoryCreate(
            title="New Story",
            content="Story content.",
            visibility="private",
            legacies=[
                LegacyAssociationCreate(
                    legacy_id=test_legacy.id, role="primary", position=0
                )
            ],
        )

        result = await story_service.create_story(
            db=db_session, user_id=test_user.id, data=data
        )

        # Check that v1 was created
        versions = await db_session.execute(
            select(StoryVersion).where(StoryVersion.story_id == result.id)
        )
        version_list = versions.scalars().all()
        assert len(version_list) == 1
        assert version_list[0].version_number == 1
        assert version_list[0].status == "active"
        assert version_list[0].source == "manual_edit"
        assert version_list[0].change_summary == "Initial version"

    @pytest.mark.asyncio
    async def test_create_story_sets_active_version_id(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
    ):
        """Creating a story should set active_version_id."""
        data = StoryCreate(
            title="New Story",
            content="Story content.",
            visibility="private",
            legacies=[
                LegacyAssociationCreate(
                    legacy_id=test_legacy.id, role="primary", position=0
                )
            ],
        )

        result = await story_service.create_story(
            db=db_session, user_id=test_user.id, data=data
        )

        story_result = await db_session.execute(
            select(Story).where(Story.id == result.id)
        )
        story = story_result.scalar_one()
        assert story.active_version_id is not None


class TestUpdateStoryVersioning:
    """Tests for versioning integration in update_story.

    Under story-save-path-performance, a content-changing save no longer
    mints a version by itself -- versions are minted only at session
    boundaries (design.md Decision 1/2). These tests cover the ordinary
    no-mint save, the two boundary rules evaluated in Step A of
    `update_story` (idle and max-interval), and that an already-open
    session continues untouched when neither threshold has been crossed.
    """

    @pytest.mark.asyncio
    async def test_update_does_not_create_new_version(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_story_public: Story,
    ):
        """An ordinary content-changing save persists the change without
        minting a version -- that's the entire point of this change. It
        does open an editing session so a later boundary can capture it."""
        # Fixture already creates v1 with active_version_id set, and no
        # session is open (pending_edit_since is None).

        data = StoryUpdate(title="Updated Title", content="Updated content.")
        story = await story_service.update_story(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story_public.id,
            data=data,
            background_tasks=BackgroundTasks(),
        )

        # No new version was minted; v1 remains the only version, still
        # active, and the response reports no minted version.
        versions_result = await db_session.execute(
            select(StoryVersion)
            .where(StoryVersion.story_id == test_story_public.id)
            .order_by(StoryVersion.version_number)
        )
        versions = versions_result.scalars().all()
        assert len(versions) == 1
        assert versions[0].status == "active"
        assert story.version_number is None

        # The story row itself does reflect the new content immediately,
        # and a fresh editing session is now open for it.
        result = await db_session.execute(
            select(Story).where(Story.id == test_story_public.id)
        )
        updated_story = result.scalar_one()
        assert updated_story.title == "Updated Title"
        assert updated_story.content == "Updated content."
        assert updated_story.pending_edit_since is not None

    @pytest.mark.asyncio
    async def test_visibility_only_update_no_new_version(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_story_public: Story,
    ):
        """Updating only visibility should not create a new version."""
        # Fixture already creates v1 with active_version_id set

        data = StoryUpdate(visibility="private")
        await story_service.update_story(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story_public.id,
            data=data,
            background_tasks=BackgroundTasks(),
        )

        versions_result = await db_session.execute(
            select(StoryVersion).where(StoryVersion.story_id == test_story_public.id)
        )
        versions = versions_result.scalars().all()
        assert len(versions) == 1  # Still only v1

    @pytest.mark.asyncio
    async def test_update_mints_version_on_idle_session_boundary(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_story_public: Story,
    ):
        """A save arriving after the previous session has gone idle mints a
        version first, capturing the content as it was already stored --
        not the content arriving in this request (design.md Decision 2)."""
        stale = datetime.now(timezone.utc) - timedelta(
            seconds=get_settings().story_edit_session_idle_seconds + 60
        )
        test_story_public.pending_edit_since = stale
        test_story_public.updated_at = stale
        await db_session.commit()

        previously_stored_content = test_story_public.content

        data = StoryUpdate(content="Brand new content for this request.")
        story = await story_service.update_story(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story_public.id,
            data=data,
            background_tasks=BackgroundTasks(),
        )

        # A version was minted by this request and reported on the
        # response; it captured the previously-stored content, not the
        # content arriving in this request.
        assert story.version_number == 2
        versions_result = await db_session.execute(
            select(StoryVersion)
            .where(StoryVersion.story_id == test_story_public.id)
            .order_by(StoryVersion.version_number)
        )
        versions = versions_result.scalars().all()
        assert len(versions) == 2
        assert versions[0].status == "inactive"
        assert versions[1].status == "active"
        assert versions[1].content == previously_stored_content

        # The incoming update was still applied, and a fresh session opened
        # to track it.
        result = await db_session.execute(
            select(Story).where(Story.id == test_story_public.id)
        )
        updated_story = result.scalar_one()
        assert updated_story.content == "Brand new content for this request."
        assert updated_story.pending_edit_since is not None

    @pytest.mark.asyncio
    async def test_update_mints_version_on_max_interval_session_boundary(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_story_public: Story,
    ):
        """A continuously active session that exceeds the max interval mints
        a version even though the idle threshold was never crossed."""
        now = datetime.now(timezone.utc)
        test_story_public.pending_edit_since = now - timedelta(
            seconds=get_settings().story_edit_session_max_seconds + 60
        )
        # Recent enough that the idle rule alone would not fire.
        test_story_public.updated_at = now - timedelta(seconds=5)
        await db_session.commit()

        data = StoryUpdate(content="Another autosave keystroke.")
        story = await story_service.update_story(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story_public.id,
            data=data,
            background_tasks=BackgroundTasks(),
        )

        assert story.version_number == 2
        versions_result = await db_session.execute(
            select(StoryVersion).where(StoryVersion.story_id == test_story_public.id)
        )
        assert len(versions_result.scalars().all()) == 2

    @pytest.mark.asyncio
    async def test_open_session_continues_without_minting(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_story_public: Story,
    ):
        """A save that arrives mid-session, with neither threshold crossed,
        leaves the session's start time untouched and mints nothing."""
        now = datetime.now(timezone.utc)
        session_start = now - timedelta(minutes=2)
        test_story_public.pending_edit_since = session_start
        test_story_public.updated_at = now - timedelta(seconds=5)
        await db_session.commit()

        data = StoryUpdate(content="Yet more typing.")
        story = await story_service.update_story(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story_public.id,
            data=data,
            background_tasks=BackgroundTasks(),
        )

        assert story.version_number is None
        versions_result = await db_session.execute(
            select(StoryVersion).where(StoryVersion.story_id == test_story_public.id)
        )
        assert len(versions_result.scalars().all()) == 1

        result = await db_session.execute(
            select(Story).where(Story.id == test_story_public.id)
        )
        updated_story = result.scalar_one()
        # Session start time is unchanged -- the session continues rather
        # than resetting.
        stored_start = updated_story.pending_edit_since
        assert stored_start is not None
        if stored_start.tzinfo is None:
            stored_start = stored_start.replace(tzinfo=timezone.utc)
        assert stored_start == session_start


class TestCloseEditSession:
    """Tests for close_edit_session -- the client's best-effort navigate-away
    hint (design.md Decision 2, `story-save-path-performance`). It mints a
    version via `mint_version_at_boundary(reason="session_close")` when a
    session is open, and is a no-op (still succeeds) otherwise.
    """

    @pytest.mark.asyncio
    async def test_close_mints_version_when_session_open(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_story_public: Story,
    ):
        """An open session is captured as a version whose `source` is the
        `session_close` -> `manual_edit` mapping from
        `_BOUNDARY_REASON_TO_SOURCE`, and `pending_edit_since` is cleared."""
        test_story_public.pending_edit_since = datetime.now(timezone.utc)
        await db_session.commit()

        await story_service.close_edit_session(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story_public.id,
            background_tasks=BackgroundTasks(),
        )

        versions_result = await db_session.execute(
            select(StoryVersion)
            .where(StoryVersion.story_id == test_story_public.id)
            .order_by(StoryVersion.version_number)
        )
        versions = versions_result.scalars().all()
        assert len(versions) == 2
        assert versions[0].status == "inactive"
        assert versions[1].status == "active"
        assert versions[1].source == "manual_edit"

        result = await db_session.execute(
            select(Story).where(Story.id == test_story_public.id)
        )
        updated_story = result.scalar_one()
        assert updated_story.pending_edit_since is None

    @pytest.mark.asyncio
    async def test_close_is_noop_when_no_session_open(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_story_public: Story,
    ):
        """No open session (fixture default: `pending_edit_since is None`)
        -- no version is minted and no error is raised."""
        assert test_story_public.pending_edit_since is None

        await story_service.close_edit_session(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story_public.id,
            background_tasks=BackgroundTasks(),
        )

        versions_result = await db_session.execute(
            select(StoryVersion).where(StoryVersion.story_id == test_story_public.id)
        )
        assert len(versions_result.scalars().all()) == 1  # Still only v1

    @pytest.mark.asyncio
    async def test_close_twice_is_idempotent(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_story_public: Story,
    ):
        """A second call after the session has already been closed mints
        nothing further -- safe for the client to call more than once."""
        test_story_public.pending_edit_since = datetime.now(timezone.utc)
        await db_session.commit()

        await story_service.close_edit_session(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story_public.id,
            background_tasks=BackgroundTasks(),
        )

        versions_result = await db_session.execute(
            select(StoryVersion).where(StoryVersion.story_id == test_story_public.id)
        )
        assert len(versions_result.scalars().all()) == 2

        # Second call: pending_edit_since is now None, so this is a no-op.
        await story_service.close_edit_session(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story_public.id,
            background_tasks=BackgroundTasks(),
        )

        versions_result = await db_session.execute(
            select(StoryVersion).where(StoryVersion.story_id == test_story_public.id)
        )
        assert len(versions_result.scalars().all()) == 2  # Unchanged

    @pytest.mark.asyncio
    async def test_close_nonexistent_story_404(
        self,
        db_session: AsyncSession,
        test_user: User,
    ):
        """A story that does not exist raises 404, same as `update_story`."""
        with pytest.raises(HTTPException) as exc:
            await story_service.close_edit_session(
                db=db_session,
                user_id=test_user.id,
                story_id=uuid4(),
                background_tasks=BackgroundTasks(),
            )
        assert exc.value.status_code == 404

    @pytest.mark.asyncio
    async def test_close_non_author_403(
        self,
        db_session: AsyncSession,
        test_user_2: User,
        test_story_public: Story,
    ):
        """A non-author is denied, matching `update_story`'s access-control
        pattern (`require_story_write_access`)."""
        with pytest.raises(HTTPException) as exc:
            await story_service.close_edit_session(
                db=db_session,
                user_id=test_user_2.id,
                story_id=test_story_public.id,
                background_tasks=BackgroundTasks(),
            )
        assert exc.value.status_code == 403
        assert "only the story author" in exc.value.detail.lower()


class TestCreateDraftStory:
    @pytest.mark.asyncio
    async def test_create_story_with_draft_status(
        self, db_session: AsyncSession, test_user: User, test_legacy: Legacy
    ):
        """Stories can be created with status='draft'."""
        data = StoryCreate(
            title="Untitled Story - Mar 1, 2026",
            content="",
            visibility="private",
            legacies=[
                LegacyAssociationCreate(
                    legacy_id=test_legacy.id, role="primary", position=0
                )
            ],
            status="draft",
        )

        story = await story_service.create_story(
            db=db_session,
            user_id=test_user.id,
            data=data,
        )
        assert story.status == "draft"

    @pytest.mark.asyncio
    async def test_create_story_defaults_to_published(
        self, db_session: AsyncSession, test_user: User, test_legacy: Legacy
    ):
        """Stories default to status='published' when not specified."""
        data = StoryCreate(
            title="A real story",
            content="Some content",
            visibility="private",
            legacies=[
                LegacyAssociationCreate(
                    legacy_id=test_legacy.id, role="primary", position=0
                )
            ],
        )

        story = await story_service.create_story(
            db=db_session,
            user_id=test_user.id,
            data=data,
        )
        assert story.status == "published"


class TestDraftStoryVisibility:
    """Tests that draft stories are filtered correctly in list endpoints."""

    @pytest.mark.asyncio
    async def test_draft_stories_visible_to_author(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
    ):
        """Authors can see their own draft stories in the list."""
        data = StoryCreate(
            title="Draft story",
            content="",
            visibility="private",
            legacies=[
                LegacyAssociationCreate(
                    legacy_id=test_legacy.id, role="primary", position=0
                )
            ],
            status="draft",
        )
        draft = await story_service.create_story(
            db=db_session, user_id=test_user.id, data=data
        )
        stories = await story_service.list_legacy_stories(
            db=db_session, legacy_id=test_legacy.id, user_id=test_user.id
        )
        story_ids = [s.id for s in stories]
        assert draft.id in story_ids

    @pytest.mark.asyncio
    async def test_draft_stories_hidden_from_others(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_user_2: User,
    ):
        """Other users cannot see draft stories."""
        data = StoryCreate(
            title="Draft story",
            content="",
            visibility="private",
            legacies=[
                LegacyAssociationCreate(
                    legacy_id=test_legacy.id, role="primary", position=0
                )
            ],
            status="draft",
        )
        draft = await story_service.create_story(
            db=db_session, user_id=test_user.id, data=data
        )
        # Add test_user_2 as a legacy member so they can see private stories,
        # but they still must not see another user's drafts
        from app.models.legacy import LegacyMember as _LegacyMember

        db_session.add(
            _LegacyMember(
                legacy_id=test_legacy.id,
                user_id=test_user_2.id,
                role="admirer",
            )
        )
        await db_session.flush()

        stories = await story_service.list_legacy_stories(
            db=db_session, legacy_id=test_legacy.id, user_id=test_user_2.id
        )
        story_ids = [s.id for s in stories]
        assert draft.id not in story_ids


class TestGetStoryDetailVersioning:
    """Tests for version info in get_story_detail."""

    @pytest.mark.asyncio
    async def test_detail_includes_version_count(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_story_public: Story,
    ):
        """GET story detail should include version_count for author."""
        # Fixture already creates v1 with active_version_id set

        result = await story_service.get_story_detail(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story_public.id,
        )
        assert result.version_count == 1

    @pytest.mark.asyncio
    async def test_detail_includes_has_draft(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_story_public: Story,
    ):
        """GET story detail should include has_draft for author."""
        # Fixture already creates v1 with active_version_id set

        result = await story_service.get_story_detail(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story_public.id,
        )
        assert result.has_draft is False
