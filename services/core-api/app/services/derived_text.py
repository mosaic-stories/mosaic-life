"""Reading a media item's derived text through the World API.

``page-to-story`` design D5 (a): whoever can read the source can read its
derived text. The read decision is ``media_access.require_media_read``; the
legacy scope is ``world_media.in_legacy_scope`` plus the caller's own uploads
started through this legacy. Every refusal answers the same 404 as a media id
that does not exist.

This is a read for a member's screen only. It notes no World change, and
nothing in knowledge gathering, retrieval or AI context calls it (derived text
is never a knowledge source).
"""

from __future__ import annotations

from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.derived_text import DerivedText
from ..models.media import Media
from ..schemas.derived_text import WorldDerivedText
from .knowledge_read import KnowledgeAccess
from .media_access import require_media_read
from .world_media import MEDIA_NOT_FOUND, in_legacy_scope


async def _in_scope(db: AsyncSession, access: KnowledgeAccess, media: Media) -> bool:
    """Whether the item belongs to this legacy's world for the caller.

    The caller's own upload started through this legacy counts, so an uploader
    can read a page's text before any story holds the page.
    """
    if media.owner_id == access.user_id and media.upload_legacy_id == access.legacy_id:
        return True
    return await in_legacy_scope(db, access, media)


async def list_derived_texts(
    db: AsyncSession, access: KnowledgeAccess, media_id: UUID
) -> list[WorldDerivedText]:
    """Every derived text of one readable media item, oldest first.

    Raises the same 404 for a missing item, an item the caller may not read,
    and an item outside this legacy, so none discloses whether it exists or
    has derived text.
    """
    # Answers 404 with MEDIA_NOT_FOUND for a missing or unreadable item.
    media = await require_media_read(
        db, media_id, access.user_id, surface="world_derived_texts"
    )
    if not await _in_scope(db, access, media):
        raise HTTPException(status_code=404, detail=MEDIA_NOT_FOUND)

    rows = (
        (
            await db.execute(
                select(DerivedText)
                .where(DerivedText.media_id == media.id)
                .order_by(DerivedText.created_at, DerivedText.id)
            )
        )
        .scalars()
        .all()
    )
    return [
        WorldDerivedText(
            id=row.id,
            kind=row.kind,  # type: ignore[arg-type]
            language=row.language,
            text=row.text,
            segments=row.segments,
            model=row.model,
            requested_by_user_id=row.requested_by_user_id,
            created_at=row.created_at,
        )
        for row in rows
    ]
