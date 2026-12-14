"""``prepared_at``: when a file is ready for readers other than its owner
(photo-intake D4/D5). Multipart serves recordings, which need no cleaning, so
confirming one sets it."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.legacy import Legacy
from app.models.media import Media, MediaUpload
from app.models.user import User
from app.services import media as media_service

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("media_tripwire"),
]


async def test_confirm_multipart_sets_prepared_at(
    db_session: AsyncSession, test_user: User, test_legacy: Legacy
) -> None:
    media = Media(
        owner_id=test_user.id,
        filename="recording.webm",
        content_type="audio/webm",
        size_bytes=2048,
        storage_path=f"user/{test_user.id}/{uuid4()}.webm",
    )
    db_session.add(media)
    await db_session.flush()
    upload = MediaUpload(
        media_id=media.id,
        upload_id="u-1",
        part_size=1024,
        part_count=2,
        declared_size=2048,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    db_session.add(upload)
    await db_session.commit()
    assert media.prepared_at is None

    await media_service.confirm_multipart(db_session, media, upload)

    assert media.confirmed_at is not None
    assert media.prepared_at == media.confirmed_at
    assert media.details_read_at is None
    assert media.suggested_taken_on is None
    assert media.suggested_place is None
