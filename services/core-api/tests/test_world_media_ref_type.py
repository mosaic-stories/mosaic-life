"""The world change log accepts ``media`` as a ref type (story-attachments D6)."""

from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.legacy import Legacy
from app.models.user import User
from app.models.world import REF_TYPES, WorldChange
from app.services.knowledge_read import KnowledgeAccess
from app.services.world_changes import note_change
from app.services.world_snapshot import ChangedIds, changes_since


def test_media_is_a_ref_type() -> None:
    assert "media" in REF_TYPES
    assert ChangedIds().media == set()


@pytest.mark.asyncio
async def test_note_change_media_commits(
    db_session: AsyncSession, test_legacy: Legacy
) -> None:
    media_id = uuid4()
    note_change(db_session, test_legacy.id, "media.created", "media", media_id)
    await db_session.commit()

    rows = (
        (
            await db_session.execute(
                select(WorldChange).where(WorldChange.legacy_id == test_legacy.id)
            )
        )
        .scalars()
        .all()
    )
    assert [(r.kind, r.ref_type, r.ref_id) for r in rows] == [
        ("media.created", "media", media_id)
    ]


@pytest.mark.asyncio
async def test_changes_since_collects_media_ids(
    db_session: AsyncSession, test_legacy: Legacy, test_user: User
) -> None:
    media_id = uuid4()
    note_change(db_session, test_legacy.id, "media.updated", "media", media_id)
    await db_session.commit()

    access = KnowledgeAccess(
        user_id=test_user.id,
        legacy_id=test_legacy.id,
        role="creator",
        can_review=True,
    )
    changed = await changes_since(db_session, access, 0)
    assert changed.media == {media_id}
