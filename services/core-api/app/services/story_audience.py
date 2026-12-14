"""The audience preview for a story and its files (``getStoryAudience``).

``story-attachments`` design D1, owner decision 2026-12-05: before sharing, the
author sees every effective legacy audience, including active link grants, the
whole files being shared, and any existing gallery audience. The preview reads
the same current grants as ``can_read_story`` and ``can_read_media``:

* ``personal``: the author only.
* ``private``: active members of the story's legacies, and active members of
  any legacy that an active link grants the story (the story legacy's side
  shares ``all``, or shares this story selectively).
* ``public``: anyone.

A draft is author-only until it is published; the preview says so and still
lists who reads it once published.

``audience_version`` digests the effective audience (visibility, legacies and
how they are reached, and the files). A sharing write on a captured story may
send it back as ``confirmed_audience``; when the audience differs at write
time the write answers 409 with the refreshed preview and changes nothing.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Sequence
from uuid import UUID

from fastapi import HTTPException
from opentelemetry import trace
from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.associations import StoryLegacy
from ..models.legacy import Legacy, LegacyMember
from ..models.legacy_link import LegacyLink, LegacyLinkShare
from ..models.media import Media
from ..models.story import Story
from ..models.story_attachment import StoryAttachment
from ..schemas.world import (
    WorldAudienceFile,
    WorldAudienceGalleryLegacy,
    WorldAudienceLegacy,
    WorldStoryAudience,
)
from .capture_rules import is_captured_story
from .media_access import gallery_audiences
from .story_access import ACTIVE_ROLES

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.audience")

AUDIENCE_CHANGED = "audience_changed"
MAX_PREVIEW_LEGACIES = 20


async def _story_legacy_ids(db: AsyncSession, story_id: UUID) -> list[UUID]:
    rows = await db.execute(
        select(StoryLegacy.legacy_id).where(StoryLegacy.story_id == story_id)
    )
    return sorted(set(rows.scalars().all()), key=str)


async def _linked_audiences(
    db: AsyncSession, story_id: UUID, legacy_ids: Sequence[UUID]
) -> dict[UUID, UUID]:
    """Legacies an active link grants the story, each with the granting legacy.

    Mirrors ``get_linked_legacy_filters`` as ``can_read_story`` applies it: a
    member of legacy L reads a private story of legacy S when an active link
    joins L and S and S's side shares ``all`` or shares this story.
    """
    if not legacy_ids:
        return {}
    story_legacies = set(legacy_ids)
    links = (
        (
            await db.execute(
                select(LegacyLink).where(
                    LegacyLink.status == "active",
                    or_(
                        LegacyLink.requester_legacy_id.in_(story_legacies),
                        LegacyLink.target_legacy_id.in_(story_legacies),
                    ),
                )
            )
        )
        .scalars()
        .all()
    )
    selective: set[tuple[UUID, UUID]] = set()
    if links:
        shares = await db.execute(
            select(
                LegacyLinkShare.legacy_link_id, LegacyLinkShare.source_legacy_id
            ).where(
                LegacyLinkShare.legacy_link_id.in_([link.id for link in links]),
                LegacyLinkShare.resource_type == "story",
                LegacyLinkShare.resource_id == story_id,
            )
        )
        selective = {(row[0], row[1]) for row in shares.all()}

    reached: dict[UUID, UUID] = {}
    for link in sorted(links, key=lambda item: str(item.id)):
        sides = (
            (
                link.requester_legacy_id,
                link.requester_share_mode,
                link.target_legacy_id,
            ),
            (link.target_legacy_id, link.target_share_mode, link.requester_legacy_id),
        )
        for source, share_mode, other in sides:
            if source not in story_legacies or other in story_legacies:
                continue
            if share_mode == "all" or (link.id, source) in selective:
                reached.setdefault(other, source)
    return reached


async def _legacy_names(db: AsyncSession, ids: set[UUID]) -> dict[UUID, str]:
    if not ids:
        return {}
    rows = await db.execute(select(Legacy.id, Legacy.name).where(Legacy.id.in_(ids)))
    return {row[0]: row[1] for row in rows.all()}


async def _member_counts(
    db: AsyncSession, ids: set[UUID], author_id: UUID
) -> dict[UUID, tuple[int, int]]:
    """Per legacy: active members, and active members other than the author."""
    if not ids:
        return {}
    rows = await db.execute(
        select(
            LegacyMember.legacy_id,
            func.count(),
            func.sum(case((LegacyMember.user_id != author_id, 1), else_=0)),
        )
        .where(LegacyMember.legacy_id.in_(ids), LegacyMember.role.in_(ACTIVE_ROLES))
        .group_by(LegacyMember.legacy_id)
    )
    return {row[0]: (int(row[1]), int(row[2] or 0)) for row in rows.all()}


async def _files(
    db: AsyncSession, story_id: UUID, author_id: UUID
) -> list[WorldAudienceFile]:
    rows = (
        await db.execute(
            select(StoryAttachment, Media)
            .join(Media, Media.id == StoryAttachment.media_id)
            .where(StoryAttachment.story_id == story_id)
            .order_by(StoryAttachment.position, StoryAttachment.media_id)
        )
    ).all()
    galleries = await gallery_audiences(db, [media.id for _row, media in rows])
    names = await _legacy_names(
        db, {legacy_id for ids in galleries.values() for legacy_id in ids}
    )
    return [
        WorldAudienceFile(
            media_id=media.id,
            filename=media.filename,
            content_type=media.content_type,
            role=attachment.role,
            in_gallery=bool(galleries.get(media.id)),
            gallery_audiences=[
                WorldAudienceGalleryLegacy(
                    legacy_id=legacy_id, legacy_name=names.get(legacy_id, "")
                )
                for legacy_id in galleries.get(media.id, [])
            ],
            owned_by_other=media.owner_id != author_id,
        )
        for attachment, media in rows
    ]


async def require_member_legacies(
    db: AsyncSession, user_id: UUID, legacy_ids: Sequence[UUID]
) -> None:
    """422 unless the caller is an active member of every legacy to preview.

    A missing legacy and one the caller does not belong to answer alike, so
    the preview never names a legacy the author could not share with.
    """
    wanted = set(legacy_ids)
    if len(wanted) > MAX_PREVIEW_LEGACIES:
        raise HTTPException(status_code=422, detail="Too many legacies")
    if not wanted:
        raise HTTPException(status_code=422, detail="Name at least one legacy")
    found = set(
        (
            await db.execute(
                select(LegacyMember.legacy_id).where(
                    LegacyMember.user_id == user_id,
                    LegacyMember.legacy_id.in_(wanted),
                    LegacyMember.role.in_(ACTIVE_ROLES),
                )
            )
        )
        .scalars()
        .all()
    )
    if found != wanted:
        raise HTTPException(
            status_code=422, detail="You can only share with legacies you belong to"
        )


def audience_digest(
    visibility: str,
    audiences: Sequence[WorldAudienceLegacy],
    files: Sequence[WorldAudienceFile],
) -> str:
    """A stable digest of who could read the story and which files it opens.

    Member counts and names are left out: the audience is the set of legacies
    and how each is reached (including the legacy a link comes through), and
    each file with the galleries that hold it, as the owner decision names it.
    """
    canonical = {
        "visibility": visibility,
        "audiences": sorted(
            [str(a.legacy_id), a.via, str(a.via_legacy_id or "")] for a in audiences
        ),
        "files": sorted(
            [str(f.media_id), sorted(str(g.legacy_id) for g in f.gallery_audiences)]
            for f in files
        ),
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()[:32]


async def compute_story_audience(
    db: AsyncSession,
    story: Story,
    *,
    visibility: str | None = None,
    legacy_ids: Sequence[UUID] | None = None,
) -> WorldStoryAudience:
    """The preview for *story*, as it stands or with the given changes applied.

    Callers authorize first (author only) and validate ``legacy_ids``.
    """
    with tracer.start_as_current_span("story.audience.compute") as span:
        span.set_attribute("story_id", str(story.id))
        target_visibility = visibility or story.visibility
        target_legacies = (
            sorted(set(legacy_ids), key=str)
            if legacy_ids is not None
            else await _story_legacy_ids(db, story.id)
        )

        reached: dict[UUID, UUID] = {}
        if target_visibility == "private":
            reached = await _linked_audiences(db, story.id, target_legacies)
        direct = target_legacies if target_visibility != "personal" else []

        ids = set(direct) | set(reached)
        names = await _legacy_names(db, ids)
        counts = await _member_counts(db, ids, story.author_id)
        audiences = [
            WorldAudienceLegacy(
                legacy_id=legacy_id,
                legacy_name=names.get(legacy_id, ""),
                via="story_legacy",
                member_count=counts.get(legacy_id, (0, 0))[0],
            )
            for legacy_id in direct
        ] + [
            WorldAudienceLegacy(
                legacy_id=legacy_id,
                legacy_name=names.get(legacy_id, ""),
                via="link",
                via_legacy_id=source,
                member_count=counts.get(legacy_id, (0, 0))[0],
            )
            for legacy_id, source in sorted(reached.items(), key=lambda i: str(i[0]))
        ]

        public = target_visibility == "public"
        draft = story.status == "draft"
        others = any(counts.get(a.legacy_id, (0, 0))[1] for a in audiences)
        files = await _files(db, story.id, story.author_id)
        captured = await is_captured_story(db, story)

        span.set_attribute("visibility", target_visibility)
        span.set_attribute("audience_count", len(audiences))
        span.set_attribute("file_count", len(files))
        span.set_attribute("captured", captured)
        return WorldStoryAudience(
            story_id=story.id,
            visibility=target_visibility,  # type: ignore[arg-type]
            legacy_ids=target_legacies,
            draft=draft,
            captured=captured,
            public=public,
            only_you=draft or not (public or others),
            audiences=audiences,
            files=files,
            derived_text=[],
            audience_version=audience_digest(target_visibility, audiences, files),
        )


async def require_confirmed_audience(
    db: AsyncSession,
    story: Story,
    confirmed_audience: str | None,
    *,
    visibility: str | None,
    legacy_ids: Sequence[UUID] | None,
    surface: str,
) -> None:
    """409 with the refreshed preview when a captured story's audience moved.

    Applies only when the client sent ``confirmed_audience`` and the story is a
    capture; otherwise the write proceeds as before. Call before the write
    changes anything.
    """
    if confirmed_audience is None or not await is_captured_story(db, story):
        return
    preview = await compute_story_audience(
        db, story, visibility=visibility, legacy_ids=legacy_ids
    )
    matched = preview.audience_version == confirmed_audience
    trace.get_current_span().set_attribute("audience.confirmed", matched)
    if matched:
        return
    logger.info(
        "story.audience_changed",
        extra={"story_id": str(story.id), "surface": surface},
    )
    raise HTTPException(
        status_code=409,
        detail={
            "code": AUDIENCE_CHANGED,
            "message": "Who can see this changed. Review the audience and "
            "confirm again.",
            "audience": preview.model_dump(mode="json"),
        },
    )
