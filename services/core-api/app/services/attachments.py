"""Attach media to a story and detach it (``story-attachments`` design D2, D6).

Only the story's author attaches, and only their own confirmed media. Attaching
never adds the media to a gallery, so ``added_by`` is always the media's owner
and the media read rule (``media_access``) counts the attachment.

Both writes note ``story.updated`` for the story in each of its legacies, so the
World change log moves. They note nothing for the media item: the delta already
carries the media attached to a changed story, and noting ``media.updated``
would resend a gallery photo to members who cannot see the story (design D6).
The services do NOT commit: the caller owns the transaction, so a capture can
attach inside its own.

Status codes: 403 for a non-author, 404 for another author's draft, a missing
attachment, or a story outside the route's legacy (``load_story_in_legacy``),
422 for malformed input,
unowned or unconfirmed media, a story already holding the maximum, and a
``source`` or capture-originated file that would be placed publicly
(``capture_rules``).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from opentelemetry import trace
from pydantic import ValidationError
from sqlalchemy import func, inspect, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.associations import StoryLegacy
from ..models.media import Media
from ..models.story import Story
from ..models.story_attachment import ATTACHMENT_ROLES, StoryAttachment
from ..observability.metrics import STORY_ATTACHMENTS
from ..schemas.world import PageRange, SpanRange, parse_attachment_range
from .capture_rules import SOURCE_ROLE, ensure_source_attach_allowed
from .story_access import require_story_write_access
from .world_changes import note_change

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.attachments")

MAX_ATTACHMENTS_PER_STORY = 50


def _validated_range(
    raw: SpanRange | PageRange | Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    """The range as a stored object, or 422 when it is malformed."""
    if raw is None:
        return None
    try:
        parsed = parse_attachment_range(
            raw.model_dump() if isinstance(raw, (SpanRange, PageRange)) else dict(raw)
        )
    except (ValidationError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="Invalid attachment range") from exc
    return parsed.model_dump() if parsed is not None else None


async def _story_legacy_ids(db: AsyncSession, story: Story) -> list[UUID]:
    """The story's legacies, from rows the session keeps alive until the commit."""
    if "legacy_associations" in inspect(story).unloaded:
        await db.refresh(story, ["legacy_associations"])
    return sorted({row.legacy_id for row in story.legacy_associations}, key=str)


async def load_story_in_legacy(
    db: AsyncSession,
    legacy_id: UUID,
    story_id: UUID,
    user_id: UUID,
    *,
    action: str = "attach media to",
) -> Story:
    """The story for an attachment write made through one legacy (World routes).

    404 when the story is not in that legacy, before any other check, so a
    route scoped to one legacy never discloses another legacy's story. Then
    the story write rule: 404 for another author's draft, 403 for a non-author.
    """
    in_legacy = await db.scalar(
        select(StoryLegacy.story_id).where(
            StoryLegacy.story_id == story_id, StoryLegacy.legacy_id == legacy_id
        )
    )
    if in_legacy is None:
        raise HTTPException(status_code=404, detail="Story not found")
    return await require_story_write_access(db, story_id, user_id, action=action)


def _note(db: AsyncSession, legacy_ids: list[UUID], story_id: UUID) -> None:
    for legacy_id in legacy_ids:
        note_change(db, legacy_id, "story.updated", "story", story_id)


async def attach(
    db: AsyncSession,
    story: Story,
    media: Media,
    role: str,
    position: int | None,
    range: SpanRange | PageRange | Mapping[str, Any] | None,
    user_id: UUID,
) -> StoryAttachment:
    """Attach *media* to *story*, or update the existing attachment (upsert).

    ``position`` None appends after the story's last attachment (max + 1, or 0
    for the first). A given position is stored as is; attachments are listed by
    position. Re-attaching an item replaces its role, position and range.
    """
    story = await require_story_write_access(
        db, story.id, user_id, action="attach media to"
    )
    if role not in ATTACHMENT_ROLES:
        raise HTTPException(status_code=422, detail="Invalid attachment role")
    if position is not None and position < 0:
        raise HTTPException(status_code=422, detail="Invalid attachment position")
    stored_range = _validated_range(range)
    if media.owner_id != user_id:
        raise HTTPException(
            status_code=422, detail="You can only attach media you uploaded"
        )
    if media.confirmed_at is None:
        raise HTTPException(status_code=422, detail="The upload has not been confirmed")
    if media.consent is not None and (not media.from_capture or role != SOURCE_ROLE):
        raise HTTPException(422, "Recordings must be attached through a capture.")
    if role == SOURCE_ROLE or media.from_capture:
        # A capture-originated file stays capture material in any role.
        await ensure_source_attach_allowed(db, story, media.id)

    with tracer.start_as_current_span("story.attachment.attach") as span:
        span.set_attribute("story_id", str(story.id))
        span.set_attribute("media_id", str(media.id))
        span.set_attribute("role", role)
        legacy_ids = await _story_legacy_ids(db, story)
        existing = await db.get(StoryAttachment, (story.id, media.id))
        if existing is None:
            count, last = (
                await db.execute(
                    select(
                        func.count(StoryAttachment.media_id),
                        func.max(StoryAttachment.position),
                    ).where(StoryAttachment.story_id == story.id)
                )
            ).one()
            if count >= MAX_ATTACHMENTS_PER_STORY:
                raise HTTPException(
                    status_code=422,
                    detail=f"A story holds at most {MAX_ATTACHMENTS_PER_STORY} "
                    "attachments",
                )
            row = StoryAttachment(
                story_id=story.id,
                media_id=media.id,
                role=role,
                position=position
                if position is not None
                else (last + 1 if count else 0),
                range=stored_range,
                added_by=media.owner_id,
            )
            db.add(row)
        else:
            row = existing
            row.role = role
            if position is not None:
                row.position = position
            row.range = stored_range
        await db.flush()
        _note(db, legacy_ids, story.id)

    STORY_ATTACHMENTS.labels(action="attach", role=role).inc()
    logger.info(
        "media.attached",
        extra={
            "story_id": str(story.id),
            "media_id": str(media.id),
            "user_id": str(user_id),
            "role": role,
        },
    )
    return row


async def detach(db: AsyncSession, story: Story, media: Media, user_id: UUID) -> None:
    """Remove *media* from *story*; 404 when it is not attached."""
    story = await require_story_write_access(
        db, story.id, user_id, action="detach media from"
    )
    with tracer.start_as_current_span("story.attachment.detach") as span:
        span.set_attribute("story_id", str(story.id))
        span.set_attribute("media_id", str(media.id))
        row = await db.get(StoryAttachment, (story.id, media.id))
        if row is None:
            raise HTTPException(status_code=404, detail="Attachment not found")
        legacy_ids = await _story_legacy_ids(db, story)
        role = row.role
        await db.delete(row)
        await db.flush()
        _note(db, legacy_ids, story.id)

    STORY_ATTACHMENTS.labels(action="detach", role=role).inc()
    logger.info(
        "media.detached",
        extra={
            "story_id": str(story.id),
            "media_id": str(media.id),
            "user_id": str(user_id),
            "role": role,
        },
    )
