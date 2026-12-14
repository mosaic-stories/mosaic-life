"""Inline story images that can become illustration attachments (photo-intake D10).

A story body shows a photo through a Markdown image link. Two URL forms name a
media item:

* the stable API form the editor inserts, ``/api/media/{uuid}/content``,
  relative or absolute;
* the direct storage form older stories hold, ``http(s)://…/users/{user}/{uuid}.{ext}``,
  which :func:`app.services.story.normalize_media_urls_for_story_content`
  rewrites to the API form on read.

Both functions here share :data:`IMAGE_LINK_RE` and :func:`storage_media_id`
with that rewrite, so whatever it rewrites is also recognised here.

:func:`eligible_inline_media` decides which referenced items the story's
author could attach as an ``illustration``, with the same check :func:`attach`
uses (:func:`app.services.attachments.attach_refusal`), and within the
per-story cap. It never writes and never raises for an ineligible or missing
id: those are only counted. Attaching, and the span and log for it, belong to
the caller. :func:`sync_inline_attachments` (task 7.2) is the attaching call
the six story content writes make; 7.3's backfill reuses it.
"""

from __future__ import annotations

import logging
import re
from typing import NamedTuple
from urllib.parse import urlparse
from uuid import UUID

from fastapi import HTTPException
from opentelemetry import trace
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models.media import Media
from ...models.story import Story
from ...models.story_attachment import ROLE_ILLUSTRATION, StoryAttachment
from ..attachments import MAX_ATTACHMENTS_PER_STORY, attach, attach_refusal

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.photos.inline")

# A Markdown image link: ``![alt](url "optional title")``. Groups: alt text,
# URL, the title part with its leading whitespace (or None).
IMAGE_LINK_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)(\s+\"[^\"]*\")?\)")

# The path of a direct storage URL: ``/users/{user}/{uuid}.{ext}``.
MEDIA_OBJECT_PATH_RE = re.compile(r"^/users/[0-9a-fA-F-]+/([0-9a-fA-F-]{36})\.[^/]+$")

# The path of the stable API URL: ``/api/media/{uuid}/content``.
MEDIA_CONTENT_PATH_RE = re.compile(r"^/api/media/([0-9a-fA-F-]{36})/content$")


def storage_media_id(url: str) -> str | None:
    """The media id in a direct storage URL, as written, or None.

    Only an absolute ``http`` or ``https`` URL whose path is
    ``/users/{user}/{uuid}.{ext}`` counts. The id is not validated as a UUID,
    so the read-time rewrite keeps its behaviour for any such link.
    """
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"}:
        return None
    path_match = MEDIA_OBJECT_PATH_RE.match(parsed.path)
    return path_match.group(1) if path_match else None


def _content_media_id(url: str) -> str | None:
    """The media id in an ``/api/media/{uuid}/content`` URL, relative or absolute."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    if parsed.scheme not in {"", "http", "https"}:
        return None
    path_match = MEDIA_CONTENT_PATH_RE.match(parsed.path)
    return path_match.group(1) if path_match else None


def extract_media_ids(content: str | None) -> list[UUID]:
    """Media ids named by Markdown image links in *content*.

    In document order, each id once. Links in neither URL form, and ids that
    are not valid UUIDs, are ignored.
    """
    if not content:
        return []
    found: dict[UUID, None] = {}
    for match in IMAGE_LINK_RE.finditer(content):
        url = match.group(2)
        raw = _content_media_id(url) or storage_media_id(url)
        if raw is None:
            continue
        try:
            media_id = UUID(raw)
        except ValueError:
            continue
        found.setdefault(media_id, None)
    return list(found)


class InlineSelection(NamedTuple):
    """The outcome of :func:`eligible_inline_media`.

    ``eligible``: media to attach as illustrations, in document order.
    ``skipped``: referenced ids that will not be attached: missing, not an
    image, refused by the attach rule, or beyond the per-story cap. Ids
    already attached to the story are neither eligible nor skipped.
    """

    eligible: list[Media]
    skipped: int


async def eligible_inline_media(
    db: AsyncSession,
    story: Story,
    author_id: UUID | None = None,
    *,
    media_ids: list[UUID] | None = None,
) -> InlineSelection:
    """The inline images in *story*'s body its author may attach (D10).

    *author_id* defaults to ``story.author_id``; it is the user the
    attachments would be made as. An item is eligible when it exists, is an
    image, is not already attached to the story, and
    :func:`~app.services.attachments.attach_refusal` allows it for that user
    as an ``illustration``. At most ``MAX_ATTACHMENTS_PER_STORY`` attachments
    in all: once the story's existing attachments and those chosen so far
    reach it, the rest are skipped.

    No query when the body names no media. Otherwise one query loads the
    referenced media with whether each is attached and the story's attachment
    count; the attach rule adds queries only for media that are not the
    author's own or that came from a capture. Never writes and never raises
    for an ineligible id.

    *media_ids* is the body's :func:`extract_media_ids`, for a caller that has
    already parsed it, so a save parses once.
    """
    ids = media_ids if media_ids is not None else extract_media_ids(story.content)
    if not ids:
        return InlineSelection([], 0)
    user_id = author_id if author_id is not None else story.author_id

    attachment_count = (
        select(func.count(StoryAttachment.media_id))
        .where(StoryAttachment.story_id == story.id)
        .scalar_subquery()
    )
    rows = (
        await db.execute(
            select(
                Media,
                StoryAttachment.media_id.is_not(None),
                attachment_count,
            )
            .outerjoin(
                StoryAttachment,
                (StoryAttachment.media_id == Media.id)
                & (StoryAttachment.story_id == story.id),
            )
            .where(Media.id.in_(ids))
        )
    ).all()
    by_id = {media.id: (media, bool(attached)) for media, attached, _count in rows}
    existing = int(rows[0][2]) if rows else 0
    room = max(MAX_ATTACHMENTS_PER_STORY - existing, 0)

    eligible: list[Media] = []
    skipped = 0
    for media_id in ids:
        found = by_id.get(media_id)
        if found is None:
            skipped += 1
            continue
        media, attached = found
        if attached:
            continue
        if not media.content_type.startswith("image/") or len(eligible) >= room:
            skipped += 1
            continue
        refusal = await attach_refusal(
            db, story, media, user_id, role=ROLE_ILLUSTRATION
        )
        if refusal is not None:
            skipped += 1
            continue
        eligible.append(media)
    return InlineSelection(eligible, skipped)


class InlineSync(NamedTuple):
    """The outcome of :func:`sync_inline_attachments`, counts only."""

    attached: int
    skipped: int


async def sync_inline_attachments(db: AsyncSession, story: Story) -> InlineSync:
    """Attach the story's eligible inline images as illustrations (D10).

    Called in the caller's transaction right after a write to ``story.content``
    (the six content writes of ``photo-intake`` D10). It adds attachments for
    the story's author through :func:`~app.services.attachments.attach`, which
    flushes each row and notes ``story.updated`` in the story's legacies, so
    the caller's commit carries the World change. It never detaches: removing
    an image from the body leaves its attachment. It never calls a model.

    Cost: one parse of the body. A body that names no media does nothing more:
    no query, span or log. Otherwise one eligibility query plus the attach
    rule's own checks, then one :func:`attach` per eligible image.

    An image that is not eligible is only counted. So is one whose
    :func:`attach` is refused after all (an ``HTTPException``): ``attach``
    checks everything before it writes, so a refusal leaves the session
    untouched and needs no savepoint, which would release the noted World
    changes early. A database error is not caught: it would already have
    spoiled the transaction.

    The story must already be flushed and carry its legacy associations (it
    does after the content writes). Nothing is logged but counts.
    """
    ids = extract_media_ids(story.content)
    if not ids or story.author_id is None:
        return InlineSync(0, 0)
    with tracer.start_as_current_span("story.inline_sync") as span:
        selection = await eligible_inline_media(db, story, media_ids=ids)
        attached = 0
        skipped = selection.skipped
        for media in selection.eligible:
            try:
                await attach(
                    db, story, media, ROLE_ILLUSTRATION, None, None, story.author_id
                )
            except HTTPException:
                skipped += 1
                continue
            attached += 1
        span.set_attribute("attached", attached)
        span.set_attribute("skipped", skipped)
    logger.info("story.inline_synced", extra={"attached": attached, "skipped": skipped})
    return InlineSync(attached, skipped)
