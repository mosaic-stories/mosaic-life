"""Attach media to a story and detach it (``story-attachments`` D2, D6;
``photo-intake`` D7).

Only the story's author attaches. They may attach their own confirmed media in
any role, or, as an ``illustration`` only, a prepared image another member
placed in the gallery of one of the story's legacies that the author may read
and that is not a recording or capture material. ``added_by`` is the attaching
user. Attaching never adds the media to a gallery, and an attachment by someone
other than the media's owner grants no read access (``media_access`` counts
only ``added_by = owner_id``). :func:`attach_refusal` is the one eligibility
check: inline images and recording captures reuse it.

Detaching is for the author, or for the media's owner on any story they can
read (photo-intake D7, owner control).

Both writes note ``story.updated`` for the story in each of its legacies, so the
World change log moves. They note nothing for the media item: the delta already
carries the media attached to a changed story, and noting ``media.updated``
would resend a gallery photo to members who cannot see the story (design D6).
The services do NOT commit: the caller owns the transaction, so a capture can
attach inside its own.

Status codes: 403 for a non-author, 404 for another author's draft, a missing
attachment, or a story outside the route's legacy (``load_story_in_legacy``),
422 for malformed input, media the author may not attach (with one answer for
media they may not read, so its existence is not disclosed), unconfirmed
media, a story already holding the maximum, and a ``source`` or
capture-originated file that would be placed publicly (``capture_rules``).
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Mapping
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
from ..models.story_attachment import (
    ATTACHMENT_ROLES,
    ROLE_ILLUSTRATION,
    StoryAttachment,
)
from ..observability.metrics import STORY_ATTACHMENTS
from ..schemas.world import PageRange, SpanRange, parse_attachment_range
from .capture_rules import (
    SOURCE_ROLE,
    ensure_source_attach_allowed,
    is_capture_source,
)
from .media_access import can_read_media, in_any_gallery
from .story_access import require_story_read_access, require_story_write_access
from .world_changes import note_change

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.attachments")

MAX_ATTACHMENTS_PER_STORY = 50

# One answer for media that does not exist, that the author may not read, or
# that is in none of the story's galleries, so a refusal discloses nothing.
MEDIA_NOT_ATTACHABLE = (
    "You can only attach your own media or a photo from this story's galleries"
)
UPLOAD_NOT_CONFIRMED = "The upload has not been confirmed"
RECORDING_NOT_ATTACHABLE = "Recordings must be attached through a capture."
ONLY_AS_ILLUSTRATION = "Another member's photo can only be attached as an illustration"
NOT_A_GALLERY_PHOTO = "Only a prepared photo from the gallery can be attached"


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
    detach_media_id: UUID | None = None,
) -> Story:
    """The story for an attachment write made through one legacy (World routes).

    404 when the story is not in that legacy, before any other check, so a
    route scoped to one legacy never discloses another legacy's story. Then
    the story write rule: 404 for another author's draft, 403 for a non-author.

    With ``detach_media_id`` (a detach), the owner of that media item needs
    only to read the story (photo-intake D7). Anyone else, including for an id
    that does not exist, gets the write rule, so the answer reveals nothing
    about media the caller does not own.
    """
    in_legacy = await db.scalar(
        select(StoryLegacy.story_id).where(
            StoryLegacy.story_id == story_id, StoryLegacy.legacy_id == legacy_id
        )
    )
    if in_legacy is None:
        raise HTTPException(status_code=404, detail="Story not found")
    if detach_media_id is not None:
        owner_id = await db.scalar(
            select(Media.owner_id).where(Media.id == detach_media_id)
        )
        return await _require_detach_access(db, story_id, owner_id, user_id)
    return await require_story_write_access(db, story_id, user_id, action=action)


async def _require_detach_access(
    db: AsyncSession, story_id: UUID, media_owner_id: UUID | None, user_id: UUID
) -> Story:
    """The story, for its author or for the owner of the media being detached.

    The media's owner may detach it from any story they can read (photo-intake
    D7, owner control): 404 for another author's draft, 403 for a story they
    cannot read. Everyone else needs the story write rule.
    """
    if media_owner_id is not None and media_owner_id == user_id:
        return await require_story_read_access(db, story_id, user_id)
    return await require_story_write_access(
        db, story_id, user_id, action="detach media from"
    )


async def media_attach_refusal(
    db: AsyncSession,
    media: Media,
    user_id: UUID,
    legacy_ids: Collection[UUID],
    *,
    role: str = ROLE_ILLUSTRATION,
) -> str | None:
    """Why *user_id* may not attach *media* to a story in *legacy_ids*, or None.

    The media side of the attach rule (story-attachments D2, photo-intake D7),
    for callers that have no story yet, such as a recording capture's
    illustrations (photo-intake D9). It checks neither the story write rule
    nor capture placement nor the per-story cap; :func:`attach_refusal` adds
    placement for a known story.

    * The user's own media: confirmed, and a recording only as a capture
      ``source``.
    * Someone else's media: only as an ``illustration``, and only a confirmed,
      prepared image the user may read, in the gallery of one of
      *legacy_ids*, that is not a recording or capture material.

    Media the user may not read, or that is in none of those galleries, gets
    :data:`MEDIA_NOT_ATTACHABLE`, the same answer as a missing id.
    """
    if media.owner_id == user_id:
        if media.confirmed_at is None:
            return UPLOAD_NOT_CONFIRMED
        if media.consent is not None and (
            not media.from_capture or role != SOURCE_ROLE
        ):
            return RECORDING_NOT_ATTACHABLE
        return None

    if not legacy_ids:
        return MEDIA_NOT_ATTACHABLE
    readable, _reason = await can_read_media(db, media, user_id, surface="attach")
    if not readable:
        return MEDIA_NOT_ATTACHABLE
    if not await in_any_gallery(db, media.id, legacy_ids):
        return MEDIA_NOT_ATTACHABLE
    if role != ROLE_ILLUSTRATION:
        return ONLY_AS_ILLUSTRATION
    if (
        media.confirmed_at is None
        or media.prepared_at is None
        or not media.content_type.startswith("image/")
        or await is_capture_source(db, media.id)
    ):
        return NOT_A_GALLERY_PHOTO
    return None


async def attach_refusal(
    db: AsyncSession,
    story: Story,
    media: Media,
    user_id: UUID,
    *,
    role: str = ROLE_ILLUSTRATION,
) -> str | None:
    """Why *user_id* may not attach *media* to *story* in *role*, or None.

    The check :func:`attach` applies to the media: :func:`media_attach_refusal`
    for the story's legacies, then the capture placement rule for a
    ``source`` or a capture-originated file. It does not check that the user
    is the story's author or that the story has room: :func:`attach` does
    both. Inline images use it to decide what to attach (photo-intake D10).
    """
    legacy_ids = await _story_legacy_ids(db, story)
    refusal = await media_attach_refusal(db, media, user_id, legacy_ids, role=role)
    if refusal is not None:
        return refusal
    if role == SOURCE_ROLE or media.from_capture:
        # A capture-originated file stays capture material in any role.
        try:
            await ensure_source_attach_allowed(db, story, media.id)
        except HTTPException as exc:
            return str(exc.detail)
    return None


async def can_attach_media(
    db: AsyncSession,
    story: Story,
    media: Media,
    user_id: UUID,
    *,
    role: str = ROLE_ILLUSTRATION,
) -> bool:
    """Whether :func:`attach_refusal` allows it."""
    return await attach_refusal(db, story, media, user_id, role=role) is None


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

    The author only (story write rule), and only media :func:`attach_refusal`
    allows (422 with its reason otherwise).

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
    refusal = await attach_refusal(db, story, media, user_id, role=role)
    if refusal is not None:
        raise HTTPException(status_code=422, detail=refusal)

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
                # The attaching user. Only an attachment by the media's owner
                # grants read access (media_access, photo-intake D7).
                added_by=user_id,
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
    """Remove *media* from *story*; 404 when it is not attached.

    The story's author may detach anything. The media's owner may detach it
    from any story they can read (photo-intake D7).
    """
    story = await _require_detach_access(db, story.id, media.owner_id, user_id)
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
