"""Tests for ``media_storage_cleanup``: durable, FK-free and idempotent per key.

A cleanup row must outlive the media row and its owner, and enqueueing the
same storage key twice must leave one pending row. See the
``story-attachments`` change, design D8.
"""

from uuid import uuid4

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.media import Media
from app.models.media_storage_cleanup import MediaStorageCleanup
from app.models.user import User
from app.services.media_storage_cleanup import enqueue_storage_cleanup


async def _paths(db: AsyncSession) -> list[str]:
    return sorted(
        (await db.execute(select(MediaStorageCleanup.storage_path))).scalars().all()
    )


class TestShape:
    def test_has_no_foreign_keys(self) -> None:
        # It must outlive both the media row and the owner.
        assert MediaStorageCleanup.__table__.foreign_keys == set()

    @pytest.mark.asyncio
    async def test_defaults(self, fk_db: AsyncSession) -> None:
        fk_db.add(MediaStorageCleanup(storage_path="user/x/a.jpg"))
        await fk_db.commit()

        row = (await fk_db.execute(select(MediaStorageCleanup))).scalar_one()
        assert row.attempts == 0
        assert row.last_attempt_at is None
        assert row.created_at is not None


class TestDurability:
    @pytest.mark.asyncio
    async def test_survives_media_and_owner_deletion(
        self, fk_db: AsyncSession, test_media: Media, test_user: User
    ) -> None:
        path, media_id, user_id = test_media.storage_path, test_media.id, test_user.id
        # Same transaction as the delete, as the account-deletion path will do.
        await enqueue_storage_cleanup(fk_db, [path])
        await fk_db.execute(delete(Media).where(Media.id == media_id))
        await fk_db.execute(delete(User).where(User.id == user_id))
        await fk_db.commit()

        assert (
            await fk_db.execute(select(User).where(User.id == user_id))
        ).scalar_one_or_none() is None
        assert (
            await fk_db.execute(select(Media).where(Media.id == media_id))
        ).scalar_one_or_none() is None
        assert await _paths(fk_db) == [path]

    @pytest.mark.asyncio
    async def test_rolled_back_delete_leaves_no_cleanup(
        self, fk_db: AsyncSession, test_media: Media
    ) -> None:
        await enqueue_storage_cleanup(fk_db, [test_media.storage_path])
        await fk_db.execute(delete(Media).where(Media.id == test_media.id))
        await fk_db.rollback()

        assert await _paths(fk_db) == []


class TestIdempotency:
    @pytest.mark.asyncio
    async def test_duplicate_key_rejected_by_constraint(
        self, fk_db: AsyncSession
    ) -> None:
        fk_db.add(MediaStorageCleanup(storage_path="user/x/a.jpg"))
        await fk_db.commit()
        fk_db.add(MediaStorageCleanup(storage_path="user/x/a.jpg"))
        with pytest.raises(IntegrityError):
            await fk_db.commit()

    @pytest.mark.asyncio
    async def test_enqueue_same_key_twice_keeps_one_row(
        self, fk_db: AsyncSession
    ) -> None:
        await enqueue_storage_cleanup(fk_db, ["user/x/a.jpg", "user/x/a.jpg"])
        await fk_db.commit()
        await enqueue_storage_cleanup(fk_db, ["user/x/a.jpg", "user/x/b.jpg"])
        await fk_db.commit()

        assert await _paths(fk_db) == ["user/x/a.jpg", "user/x/b.jpg"]

    @pytest.mark.asyncio
    async def test_reenqueue_keeps_attempt_history(self, fk_db: AsyncSession) -> None:
        await enqueue_storage_cleanup(fk_db, ["user/x/a.jpg"])
        await fk_db.commit()
        row = (await fk_db.execute(select(MediaStorageCleanup))).scalar_one()
        row.attempts = 2
        await fk_db.commit()

        await enqueue_storage_cleanup(fk_db, ["user/x/a.jpg"])
        await fk_db.commit()

        rows = (
            (
                await fk_db.execute(
                    select(MediaStorageCleanup).execution_options(
                        populate_existing=True
                    )
                )
            )
            .scalars()
            .all()
        )
        assert [r.attempts for r in rows] == [2]

    @pytest.mark.asyncio
    async def test_enqueue_nothing_is_a_no_op(self, fk_db: AsyncSession) -> None:
        await enqueue_storage_cleanup(fk_db, [])
        await fk_db.commit()
        assert await _paths(fk_db) == []

    @pytest.mark.asyncio
    async def test_unrelated_key_is_independent(self, fk_db: AsyncSession) -> None:
        await enqueue_storage_cleanup(fk_db, [f"user/{uuid4()}/a.jpg"])
        await enqueue_storage_cleanup(fk_db, [f"user/{uuid4()}/a.jpg"])
        await fk_db.commit()
        assert len(await _paths(fk_db)) == 2
