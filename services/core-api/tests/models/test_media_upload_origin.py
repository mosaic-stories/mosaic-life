"""Tests for ``media.upload_legacy_id``: nullable, and cleared on legacy delete.

The origin grants no reads. Deleting the legacy must clear it and leave the
media row (and so the owner's file) in place. See the ``story-attachments``
change, design D5.
"""

from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.legacy import Legacy
from app.models.media import Media
from app.models.user import User

MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "alembic"
    / "versions"
    / "3924e8482583_add_media_upload_origin_and_cleanup.py"
)


async def _reload(db: AsyncSession, media_id: object) -> Media | None:
    return (
        await db.execute(
            select(Media)
            .where(Media.id == media_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


def _media(owner: User, upload_legacy_id: object = None) -> Media:
    return Media(
        owner_id=owner.id,
        filename="origin.jpg",
        content_type="image/jpeg",
        size_bytes=10,
        storage_path=f"user/{owner.id}/{uuid4()}.jpg",
        upload_legacy_id=upload_legacy_id,
    )


class TestUploadOrigin:
    @pytest.mark.asyncio
    async def test_defaults_to_null(
        self, fk_db: AsyncSession, test_media: Media
    ) -> None:
        # Media created outside the World API (and every older row) has no origin.
        assert test_media.upload_legacy_id is None

    @pytest.mark.asyncio
    async def test_roundtrip(
        self, fk_db: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        media = _media(test_user, test_legacy.id)
        fk_db.add(media)
        await fk_db.commit()

        row = await _reload(fk_db, media.id)
        assert row is not None
        assert row.upload_legacy_id == test_legacy.id

    @pytest.mark.asyncio
    async def test_unknown_legacy_rejected(
        self, fk_db: AsyncSession, test_user: User
    ) -> None:
        fk_db.add(_media(test_user, uuid4()))
        with pytest.raises(IntegrityError):
            await fk_db.commit()

    @pytest.mark.asyncio
    async def test_legacy_delete_clears_origin_and_keeps_media(
        self, fk_db: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        media = _media(test_user, test_legacy.id)
        fk_db.add(media)
        await fk_db.commit()
        media_id, legacy_id = media.id, test_legacy.id

        await fk_db.execute(delete(Legacy).where(Legacy.id == legacy_id))
        await fk_db.commit()

        assert (
            await fk_db.execute(select(Legacy).where(Legacy.id == legacy_id))
        ).scalar_one_or_none() is None
        row = await _reload(fk_db, media_id)
        assert row is not None, "the owner keeps the media when the legacy goes"
        assert row.upload_legacy_id is None
        assert row.owner_id == test_user.id

    @pytest.mark.asyncio
    async def test_legacy_delete_keeps_gallery_media(
        self, fk_db: AsyncSession, test_media: Media, test_legacy: Legacy
    ) -> None:
        # The existing gallery path: media_legacies cascades, media stays.
        test_media.upload_legacy_id = test_legacy.id
        await fk_db.commit()
        media_id = test_media.id

        await fk_db.execute(delete(Legacy).where(Legacy.id == test_legacy.id))
        await fk_db.commit()

        row = await _reload(fk_db, media_id)
        assert row is not None
        assert row.upload_legacy_id is None


class TestDeclarations:
    def test_model_fk_is_set_null(self) -> None:
        column = Media.__table__.c.upload_legacy_id
        assert column.nullable
        (fk,) = column.foreign_keys
        assert fk.target_fullname == "legacies.id"
        assert fk.ondelete == "SET NULL"
        assert column.index

    def test_migration_declares_set_null_fk(self) -> None:
        source = MIGRATION.read_text()
        assert 'down_revision = "9c870b65384e"' in source
        assert '"fk_media_upload_legacy_id"' in source
        assert 'ondelete="SET NULL"' in source
