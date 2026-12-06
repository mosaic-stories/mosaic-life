"""Where a captured story and its sources may be placed.

``story-attachments`` design D1, owner decision 2026-12-05: a new capture starts
author-only and public publishing of captures is deferred. The server refuses,
on every write path:

* making a captured story public (story create, story update, Evolve accept);
* attaching a capture source to a story that is already public;
* using a capture source as legacy artwork, which public legacies serve to
  anyone, and attaching current legacy artwork as a source.

Every refusal answers 422 before anything is written, so the prior audience is
unchanged and nothing is noted in the World change log. Ordinary stories (no
capture) keep every existing visibility choice.

``is_captured_story`` and ``is_capture_source`` are the only places that decide
what counts as a capture.
"""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import HTTPException
from opentelemetry import trace
from sqlalchemy import exists, inspect, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.legacy import Legacy
from ..models.story import Story
from ..models.story_attachment import StoryAttachment

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.capture")

CAPTURE_NOT_PUBLIC = "A captured story can't be made public"
SOURCE_ON_PUBLIC_STORY = "A capture source can't be attached to a public story"
SOURCE_AS_ARTWORK = "A capture source can't be used as legacy artwork"
ARTWORK_AS_SOURCE = "Legacy artwork can't be attached as a capture source"

SOURCE_ROLE = "source"


async def is_captured_story(db: AsyncSession, story: Story) -> bool:
    """Whether *story* is a capture, so the public-placement rule applies.

    Today: the story has at least one ``source`` attachment.

    TODO(page-to-story): C persists capture provenance on the story at draft
    creation and keeps it after the source is detached. Also return True when
    that provenance is set, so detaching the source no longer lifts the rule.
    Check it before the lookup below, which a story not yet stored skips.
    """
    if not inspect(story).has_identity:
        return False
    return bool(
        await db.scalar(
            select(
                exists().where(
                    StoryAttachment.story_id == story.id,
                    StoryAttachment.role == SOURCE_ROLE,
                )
            )
        )
    )


async def is_capture_source(db: AsyncSession, media_id: UUID) -> bool:
    """Whether the media item is a capture source on any story.

    TODO(page-to-story): also count C's persisted capture provenance.
    """
    return bool(
        await db.scalar(
            select(
                exists().where(
                    StoryAttachment.media_id == media_id,
                    StoryAttachment.role == SOURCE_ROLE,
                )
            )
        )
    )


def _refuse(detail: str, *, surface: str, **ids: UUID) -> HTTPException:
    span = trace.get_current_span()
    span.set_attribute("capture.refused", surface)
    logger.info(
        "capture.placement_refused",
        extra={"surface": surface, **{k: str(v) for k, v in ids.items()}},
    )
    return HTTPException(status_code=422, detail=detail)


async def ensure_story_visibility_allowed(
    db: AsyncSession, story: Story, visibility: str | None, *, surface: str
) -> None:
    """422 when a write would make a captured story public.

    Call before the write changes anything. Only a requested ``public``
    visibility costs a query.
    """
    if visibility != "public":
        return
    with tracer.start_as_current_span("capture.check_visibility") as span:
        span.set_attribute("story_id", str(story.id))
        span.set_attribute("surface", surface)
        captured = await is_captured_story(db, story)
        span.set_attribute("captured", captured)
    if captured:
        raise _refuse(CAPTURE_NOT_PUBLIC, surface=surface, story_id=story.id)


async def _is_legacy_artwork(db: AsyncSession, media_id: UUID) -> bool:
    return bool(
        await db.scalar(
            select(
                exists().where(
                    or_(
                        Legacy.profile_image_id == media_id,
                        Legacy.background_image_id == media_id,
                    )
                )
            )
        )
    )


async def ensure_source_attach_allowed(
    db: AsyncSession, story: Story, media_id: UUID
) -> None:
    """422 when attaching *media_id* as a ``source`` would place it publicly.

    Refused on a public story, and for media that is any legacy's artwork
    (artwork on a public legacy is served to anyone, and a legacy can become
    public later).
    """
    if story.visibility == "public":
        raise _refuse(
            SOURCE_ON_PUBLIC_STORY,
            surface="attach",
            story_id=story.id,
            media_id=media_id,
        )
    if await _is_legacy_artwork(db, media_id):
        raise _refuse(
            ARTWORK_AS_SOURCE, surface="attach", story_id=story.id, media_id=media_id
        )


async def ensure_artwork_allowed(db: AsyncSession, media_id: UUID) -> None:
    """422 when a capture source is set as a legacy's profile or background image.

    Refused whatever the legacy's visibility, because a private legacy can be
    made public later without touching its artwork.
    """
    if await is_capture_source(db, media_id):
        raise _refuse(SOURCE_AS_ARTWORK, surface="artwork", media_id=media_id)
