"""Where a captured story and its sources may be placed.

``story-attachments`` design D1, owner decision 2026-12-05: a new capture starts
author-only and public publishing of captures is deferred. The server refuses,
on every write path:

* making a captured story public (story create, story update, Evolve accept);
* attaching a capture source to a story that is already public;
* using a capture source as legacy artwork, which public legacies serve to
  anyone, and attaching current legacy artwork as a source;
* adding a capture source to a legacy's gallery, which shares it with that
  legacy's members outside the story's previewed, named-legacy sharing flow
  (capture intake likewise refuses media already shared outside the uploader).

Capture provenance is persisted (``page-to-story`` design D9): capture intake
marks the accepted pages ``Media.from_capture`` (``mark_capture_sources``) and
the draft step marks the story ``Story.from_capture`` in its own transaction,
for automated and "write it myself" drafts alike. Nothing clears either mark,
so detaching the sources, deleting the capture, deleting a page or restoring
an old version of the story leaves the policy in force. A ``source``
attachment, or any attachment of a marked file, also counts, so a story that
carries capture material in any role cannot go public while it does.

Every refusal answers 422 before anything is written, so the prior audience is
unchanged and nothing is noted in the World change log. Ordinary stories (no
capture) keep every existing visibility choice.

``is_captured_story`` and ``is_capture_source`` are the only places that decide
what counts as a capture.
"""

from __future__ import annotations

import logging
from collections.abc import Collection
from uuid import UUID

from fastapi import HTTPException
from opentelemetry import trace
from sqlalchemy import exists, inspect, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.legacy import Legacy
from ..models.media import Media
from ..models.story import Story
from ..models.story_attachment import StoryAttachment

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.capture")

CAPTURE_NOT_PUBLIC = "A captured story can't be made public"
SOURCE_ON_PUBLIC_STORY = "A capture source can't be attached to a public story"
SOURCE_AS_ARTWORK = "A capture source can't be used as legacy artwork"
ARTWORK_AS_SOURCE = "Legacy artwork can't be attached as a capture source"
SOURCE_IN_GALLERY = "A capture source can't be added to a legacy's gallery"

SOURCE_ROLE = "source"


async def mark_capture_sources(db: AsyncSession, media_ids: Collection[UUID]) -> None:
    """Mark *media_ids* as capture-originated, in the caller's transaction.

    Capture intake calls it when it accepts the pages, and the draft step calls
    it again for the pages it attaches. The mark is never cleared. It is not a
    field ``WorldMedia`` carries, so it notes no World change. Does not commit.

    A page carries no date or place suggestion (photo-intake D2), so marking it
    clears any that ``photo.details`` wrote before the page joined a capture.
    """
    if not media_ids:
        return
    await db.execute(
        update(Media)
        .where(Media.id.in_(list(media_ids)), Media.from_capture.is_(False))
        .values(from_capture=True, suggested_taken_on=None, suggested_place=None)
        .execution_options(synchronize_session="fetch")
    )


async def is_captured_story(db: AsyncSession, story: Story) -> bool:
    """Whether *story* is a capture, so the public-placement rule applies.

    True when the story carries persisted capture provenance (kept after its
    sources are detached and its capture is deleted), or when it currently has
    a ``source`` attachment or any attachment of a capture-originated file.
    """
    if story.from_capture:
        return True
    if not inspect(story).has_identity:
        return False
    return bool(
        await db.scalar(
            select(
                exists().where(
                    StoryAttachment.story_id == story.id,
                    Media.id == StoryAttachment.media_id,
                    or_(
                        StoryAttachment.role == SOURCE_ROLE,
                        Media.from_capture.is_(True),
                    ),
                )
            )
        )
    )


async def is_capture_source(db: AsyncSession, media_id: UUID) -> bool:
    """Whether the media item is a capture source.

    True when it carries persisted capture provenance (kept after detachment
    and capture deletion), or when it is attached as a ``source`` anywhere.
    """
    return bool(
        await db.scalar(
            select(
                or_(
                    exists().where(
                        Media.id == media_id,
                        or_(Media.from_capture.is_(True), Media.consent.is_not(None)),
                    ),
                    exists().where(
                        StoryAttachment.media_id == media_id,
                        StoryAttachment.role == SOURCE_ROLE,
                    ),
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
    """422 when attaching *media_id* as capture material would place it publicly.

    Called for a ``source`` attachment and for any attachment of a
    capture-originated file. Refused on a public story, and for media that is
    any legacy's artwork (artwork on a public legacy is served to anyone, and a
    legacy can become public later).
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


async def ensure_gallery_allowed(db: AsyncSession, media_id: UUID) -> None:
    """422 when a capture source would be added to a legacy's gallery.

    A gallery shares the item with every member of its legacy, outside the
    story's previewed sharing flow, so it is refused for any legacy.
    """
    if await is_capture_source(db, media_id):
        raise _refuse(SOURCE_IN_GALLERY, surface="gallery", media_id=media_id)
