"""Tests for the StoryAttachment model: constraints and cascades.

The unit-test database is SQLite, where foreign keys are off unless a
connection turns them on, so the ``fk_db`` fixture (``conftest.py``) does so. The
``range`` object check uses ``jsonb_typeof`` and is PostgreSQL-only, so its
behavioural test runs only when ``TEST_DATABASE_URL`` points at PostgreSQL; a
dialect-independent test checks that the model and the migration declare it.
"""

import re
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import CheckConstraint, delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.media import Media
from app.models.story import Story
from app.models.story_attachment import (
    ATTACHMENT_ROLES,
    ROLE_ILLUSTRATION,
    ROLE_SOURCE,
    StoryAttachment,
)
from app.models.user import User

MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "alembic"
    / "versions"
    / "9c870b65384e_add_story_attachments.py"
)


def _attachment(
    story: Story,
    media: Media,
    user: User,
    role: str = ROLE_SOURCE,
    range_: dict[str, Any] | None = None,
) -> StoryAttachment:
    return StoryAttachment(
        story_id=story.id,
        media_id=media.id,
        role=role,
        position=0,
        range=range_,
        added_by=user.id,
    )


async def _count(db: AsyncSession, model: type) -> int:
    return len((await db.execute(select(model))).scalars().all())


class TestDefaults:
    @pytest.mark.asyncio
    async def test_roundtrip_with_range(
        self, fk_db: AsyncSession, test_story: Story, test_media: Media, test_user: User
    ) -> None:
        fk_db.add(
            _attachment(
                test_story,
                test_media,
                test_user,
                ROLE_ILLUSTRATION,
                {"start_ms": 1000, "end_ms": 2000},
            )
        )
        await fk_db.commit()

        row = (await fk_db.execute(select(StoryAttachment))).scalar_one()
        assert row.role == ROLE_ILLUSTRATION
        assert row.range == {"start_ms": 1000, "end_ms": 2000}
        assert row.created_at is not None

    @pytest.mark.asyncio
    async def test_range_is_optional(
        self, fk_db: AsyncSession, test_story: Story, test_media: Media, test_user: User
    ) -> None:
        fk_db.add(_attachment(test_story, test_media, test_user))
        await fk_db.commit()

        row = (await fk_db.execute(select(StoryAttachment))).scalar_one()
        assert row.range is None


class TestRoleCheck:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("role", ATTACHMENT_ROLES)
    async def test_valid_roles_accepted(
        self,
        fk_db: AsyncSession,
        test_story: Story,
        test_media: Media,
        test_user: User,
        role: str,
    ) -> None:
        fk_db.add(_attachment(test_story, test_media, test_user, role))
        await fk_db.commit()
        assert await _count(fk_db, StoryAttachment) == 1

    @pytest.mark.asyncio
    async def test_invalid_role_rejected(
        self, fk_db: AsyncSession, test_story: Story, test_media: Media, test_user: User
    ) -> None:
        fk_db.add(_attachment(test_story, test_media, test_user, "decoration"))
        with pytest.raises(IntegrityError):
            await fk_db.commit()


class TestPrimaryKey:
    @pytest.mark.asyncio
    async def test_duplicate_story_media_pair_rejected(
        self, fk_db: AsyncSession, test_story: Story, test_media: Media, test_user: User
    ) -> None:
        fk_db.add(_attachment(test_story, test_media, test_user, ROLE_SOURCE))
        await fk_db.commit()

        # Same pair, even with a different role, is the same primary key.
        fk_db.add(_attachment(test_story, test_media, test_user, ROLE_ILLUSTRATION))
        with pytest.raises(IntegrityError):
            await fk_db.commit()


class TestCascades:
    @pytest.mark.asyncio
    async def test_deleting_story_removes_attachments_keeps_media(
        self, fk_db: AsyncSession, test_story: Story, test_media: Media, test_user: User
    ) -> None:
        fk_db.add(_attachment(test_story, test_media, test_user))
        await fk_db.commit()
        story_id, media_id = test_story.id, test_media.id

        await fk_db.execute(delete(Story).where(Story.id == story_id))
        await fk_db.commit()

        assert await _count(fk_db, StoryAttachment) == 0
        assert (
            await fk_db.execute(select(Media).where(Media.id == media_id))
        ).scalar_one_or_none() is not None

    @pytest.mark.asyncio
    async def test_deleting_media_removes_attachments_keeps_story(
        self, fk_db: AsyncSession, test_story: Story, test_media: Media, test_user: User
    ) -> None:
        fk_db.add(_attachment(test_story, test_media, test_user))
        await fk_db.commit()
        story_id, media_id = test_story.id, test_media.id

        await fk_db.execute(delete(Media).where(Media.id == media_id))
        await fk_db.commit()

        assert await _count(fk_db, StoryAttachment) == 0
        assert (
            await fk_db.execute(select(Story).where(Story.id == story_id))
        ).scalar_one_or_none() is not None


class TestRangeObjectCheck:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("bad_range", [[1, 2], "text", 5])
    async def test_non_object_range_rejected_on_postgres(
        self,
        fk_db: AsyncSession,
        test_story: Story,
        test_media: Media,
        test_user: User,
        bad_range: Any,
    ) -> None:
        if fk_db.get_bind().dialect.name != "postgresql":
            pytest.skip("jsonb_typeof check exists only on PostgreSQL")
        fk_db.add(_attachment(test_story, test_media, test_user, range_=bad_range))
        with pytest.raises(IntegrityError):
            await fk_db.commit()

    @pytest.mark.asyncio
    async def test_object_range_accepted_on_postgres(
        self, fk_db: AsyncSession, test_story: Story, test_media: Media, test_user: User
    ) -> None:
        if fk_db.get_bind().dialect.name != "postgresql":
            pytest.skip("jsonb_typeof check exists only on PostgreSQL")
        fk_db.add(_attachment(test_story, test_media, test_user, range_={"page": 3}))
        await fk_db.commit()
        assert await _count(fk_db, StoryAttachment) == 1

    def test_model_declares_range_check_for_postgresql_only(self) -> None:
        constraints = {
            c.name: c
            for c in StoryAttachment.__table__.constraints
            if isinstance(c, CheckConstraint)
        }
        # The role check is created everywhere; the jsonb_typeof one only on
        # PostgreSQL (SQLite has no jsonb_typeof).
        assert "ck_story_attachments_role" in constraints
        range_check = constraints["ck_story_attachments_range_object"]
        assert "jsonb_typeof(range) = 'object'" in str(range_check.sqltext)
        assert range_check._ddl_if is not None
        assert range_check._ddl_if.dialect == "postgresql"

    def test_migration_declares_range_check(self) -> None:
        source = MIGRATION.read_text()
        assert re.search(r"ck_story_attachments_range_object", source), (
            "migration must create the range object check"
        )
        assert "range IS NULL OR jsonb_typeof(range) = 'object'" in source
