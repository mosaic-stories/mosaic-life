"""The gallery list tells an owner which of their own photos are held back.

A new image is invisible to every other member until ``photo.details`` sets
``prepared_at`` (photo-intake D4). The owner still sees it in the list, flagged
``preparing`` so the web app can badge it and refresh until it is released.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.associations import MediaLegacy
from app.models.legacy import Legacy, LegacyMember
from app.models.media import Media
from app.models.user import User
from app.services import media as media_service

pytestmark = pytest.mark.asyncio


async def _held_back_photo(
    db: AsyncSession, owner: User, legacy: Legacy, *, prepared: bool = False
) -> Media:
    media = Media(
        owner_id=owner.id,
        filename="photo.jpg",
        content_type="image/jpeg",
        size_bytes=1024,
        storage_path=f"users/{owner.id}/{uuid4()}.jpg",
        confirmed_at=datetime.now(UTC),
        prepared_at=datetime.now(UTC) if prepared else None,
    )
    db.add(media)
    await db.flush()
    db.add(
        MediaLegacy(media_id=media.id, legacy_id=legacy.id, role="primary", position=0)
    )
    await db.commit()
    return media


async def _join(db: AsyncSession, legacy: Legacy, user: User) -> None:
    db.add(LegacyMember(legacy_id=legacy.id, user_id=user.id, role="advocate"))
    await db.commit()


async def test_owner_sees_own_held_back_photo_as_preparing(
    db_session: AsyncSession, test_user: User, test_legacy: Legacy
) -> None:
    media = await _held_back_photo(db_session, test_user, test_legacy)

    items = await media_service.list_legacy_media(
        db_session, test_user.id, test_legacy.id
    )

    assert [(i.id, i.preparing) for i in items] == [(media.id, True)]


async def test_another_member_never_sees_a_held_back_photo(
    db_session: AsyncSession,
    test_user: User,
    test_user_2: User,
    test_legacy: Legacy,
) -> None:
    await _join(db_session, test_legacy, test_user_2)
    await _held_back_photo(db_session, test_user, test_legacy)

    items = await media_service.list_legacy_media(
        db_session, test_user_2.id, test_legacy.id
    )

    assert items == []


async def test_preparing_is_false_once_the_photo_is_prepared(
    db_session: AsyncSession,
    test_user: User,
    test_user_2: User,
    test_legacy: Legacy,
) -> None:
    await _join(db_session, test_legacy, test_user_2)
    media = await _held_back_photo(db_session, test_user, test_legacy)
    media.prepared_at = datetime.now(UTC)
    await db_session.commit()

    for viewer in (test_user, test_user_2):
        items = await media_service.list_legacy_media(
            db_session, viewer.id, test_legacy.id
        )
        assert [(i.id, i.preparing) for i in items] == [(media.id, False)]


async def test_a_prepared_photo_is_not_preparing_for_its_owner(
    db_session: AsyncSession, test_user: User, test_legacy: Legacy
) -> None:
    await _held_back_photo(db_session, test_user, test_legacy, prepared=True)

    items = await media_service.list_legacy_media(
        db_session, test_user.id, test_legacy.id
    )

    assert [i.preparing for i in items] == [False]


async def test_user_media_list_flags_the_owners_held_back_photo(
    db_session: AsyncSession, test_user: User, test_legacy: Legacy
) -> None:
    await _held_back_photo(db_session, test_user, test_legacy)

    items = await media_service.list_user_media(db_session, test_user.id)

    assert [i.preparing for i in items] == [True]
