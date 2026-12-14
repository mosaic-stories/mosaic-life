"""The one media read decision, and who may change a media item.

Implements design D1 and D3 of the ``story-attachments`` OpenSpec change
(``media-access`` spec). A confirmed media item is readable by:

* its owner;
* a non-pending member of any legacy whose gallery (``media_legacies``) holds it;
* anyone who may read, under ``story-access`` with drafts author-only, a story
  to which the item's owner attached it. Attachments made by anyone else grant
  nothing.

An unconfirmed item is readable only by its owner, and so is an image not yet
prepared (``prepared_at`` null; ``photo-intake`` D4). Everyone who may not read
an item gets 404, so its existence is not disclosed.

Changing an item (caption, date, place, era, tags, people) needs its owner or a
non-pending gallery member. Read access through a story grants no change.

This is the only module that decides media read or change access. Other modules
call ``require_media_read``, ``require_media_manage`` or ``require_media_owner``
(``tests/test_media_access_boundary.py`` enforces it).
"""

from __future__ import annotations

import logging
from collections.abc import Collection
from uuid import UUID

from fastapi import HTTPException
from opentelemetry import trace
from sqlalchemy import and_, case, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import Exists

from app.models.associations import MediaLegacy, StoryLegacy
from app.models.legacy import LegacyMember
from app.models.media import Media
from app.models.story import Story
from app.models.story_attachment import StoryAttachment
from app.observability.metrics import AUTHZ_DECISIONS
from app.services.knowledge_read import KnowledgeAccess, readable_story_filters
from app.services.legacy import ROLE_LEVELS
from app.services.story_access import ACTIVE_ROLES, can_read_story

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.authz")

REASON_OWNER = "owner"
REASON_GALLERY_MEMBER = "gallery_member"
REASON_STORY_READER = "story_reader"
REASON_NONE = "none"


async def _is_gallery_member(db: AsyncSession, media_id: UUID, user_id: UUID) -> bool:
    """True when the user is a non-pending member of any legacy holding the item.

    One ``EXISTS``, so an item in several galleries the user belongs to is a
    single row, not a multi-row error.
    """
    stmt = select(
        exists().where(
            MediaLegacy.media_id == media_id,
            LegacyMember.legacy_id == MediaLegacy.legacy_id,
            LegacyMember.user_id == user_id,
            LegacyMember.role.in_(ACTIVE_ROLES),
        )
    )
    return bool((await db.execute(stmt)).scalar())


async def _reads_through_story(db: AsyncSession, media: Media, user_id: UUID) -> bool:
    """True when the user may read a story the item's owner attached it to."""
    stories = (
        (
            await db.execute(
                select(Story)
                .join(StoryAttachment, StoryAttachment.story_id == Story.id)
                .where(
                    StoryAttachment.media_id == media.id,
                    StoryAttachment.added_by == media.owner_id,
                    # The draft rule from `require_story_read_access`.
                    or_(Story.status == "published", Story.author_id == user_id),
                )
                # Public stories decide without further queries; try them first.
                .order_by(case((Story.visibility == "public", 0), else_=1), Story.id)
            )
        )
        .scalars()
        .all()
    )
    for story in stories:
        allowed, _reason = await can_read_story(db, story, user_id)
        if allowed:
            return True
    return False


async def _decide(db: AsyncSession, media: Media, user_id: UUID) -> str:
    if media.owner_id == user_id:
        return REASON_OWNER
    if media.confirmed_at is None:
        return REASON_NONE
    if media.prepared_at is None:
        # An image is held back until photo.details has removed its location
        # (photo-intake D4). Everything else gets prepared_at at confirmation.
        return REASON_NONE
    if await _is_gallery_member(db, media.id, user_id):
        return REASON_GALLERY_MEMBER
    if await _reads_through_story(db, media, user_id):
        return REASON_STORY_READER
    return REASON_NONE


async def can_read_media(
    db: AsyncSession, media: Media, user_id: UUID, *, surface: str = "media"
) -> tuple[bool, str]:
    """Return whether a user may read a media item and the deciding reason.

    The reason is one of ``owner``, ``gallery_member``, ``story_reader`` or
    ``none``. ``surface`` only labels the denial log.
    """
    with tracer.start_as_current_span("authz.can_read_media") as span:
        span.set_attribute("media_id", str(media.id))
        span.set_attribute("user_id", str(user_id))

        reason = await _decide(db, media, user_id)
        allowed = reason != REASON_NONE
        decision = "allow" if allowed else "deny"
        span.set_attribute("decision", decision)
        span.set_attribute("reason", reason)
        AUTHZ_DECISIONS.labels(
            decision=decision, reason=reason, service="core-api"
        ).inc()

        if not allowed:
            logger.warning(
                "media.access_denied",
                extra={
                    "media_id": str(media.id),
                    "user_id": str(user_id),
                    "surface": surface,
                },
            )

        return allowed, reason


async def require_media_read(
    db: AsyncSession, media_id: UUID, user_id: UUID, *, surface: str = "media"
) -> Media:
    """Load a media item the user may read, or raise 404.

    Missing, unconfirmed (unless the caller owns it) and unreadable items all
    answer 404, so existence is not disclosed. The owner and gallery
    associations are eager-loaded for detail responses.
    """
    media = (
        await db.execute(
            select(Media)
            .options(
                selectinload(Media.owner),
                selectinload(Media.legacy_associations),
            )
            .where(Media.id == media_id)
        )
    ).scalar_one_or_none()
    if media is None:
        raise HTTPException(status_code=404, detail="Media not found")

    allowed, _reason = await can_read_media(db, media, user_id, surface=surface)
    if not allowed:
        raise HTTPException(status_code=404, detail="Media not found")
    return media


def in_legacy_gallery(legacy_id: UUID) -> Exists:
    """Correlated condition on ``Media``: the item is in this legacy's gallery.

    Not an access decision by itself: the snapshot selects it as the item's
    ``in_gallery`` flag next to ``readable_media_filters``.
    """
    return (
        select(MediaLegacy.media_id)
        .where(
            MediaLegacy.media_id == Media.id,
            MediaLegacy.legacy_id == legacy_id,
        )
        .correlate(Media)
        .exists()
    )


def in_member_gallery(user_id: UUID) -> Exists:
    """Correlated condition on ``Media``: a gallery the user belongs to holds it.

    True when the gallery of any legacy where the user is a non-pending member
    holds the item, which is route (a) of ``can_read_media`` stated for a whole
    query. Not an access decision by itself: ``readable_media_filters`` adds it
    to the snapshot's conditions.
    """
    return (
        select(MediaLegacy.media_id)
        .join(LegacyMember, LegacyMember.legacy_id == MediaLegacy.legacy_id)
        .where(
            MediaLegacy.media_id == Media.id,
            LegacyMember.user_id == user_id,
            LegacyMember.role.in_(ACTIVE_ROLES),
        )
        .correlate(Media)
        .exists()
    )


async def in_any_gallery(
    db: AsyncSession, media_id: UUID, legacy_ids: Collection[UUID]
) -> bool:
    """Whether the gallery of any of these legacies holds the item.

    Not an access decision by itself: the attach rule (photo-intake D7) asks it
    after ``can_read_media``, to keep another member's photo to the galleries
    of the story's legacies.
    """
    if not legacy_ids:
        return False
    stmt = select(
        exists().where(
            MediaLegacy.media_id == media_id,
            MediaLegacy.legacy_id.in_(list(legacy_ids)),
        )
    )
    return bool(await db.scalar(stmt))


def prepared_or_owned_by(user_id: UUID) -> ColumnElement[bool]:
    """Condition on ``Media``: prepared, or owned by the user.

    A new image is held back from everyone but its owner until the
    ``photo.details`` job has removed its location and set ``prepared_at``
    (photo-intake D4). Media that needs no cleaning gets ``prepared_at`` at
    confirmation. Not an access decision by itself: it narrows one.
    """
    return or_(Media.prepared_at.is_not(None), Media.owner_id == user_id)


def readable_media_filters(
    access: KnowledgeAccess, *, any_gallery: bool = False
) -> list[ColumnElement[bool]]:
    """Conditions on ``Media`` for items the caller may read in this legacy.

    The bulk form of ``can_read_media`` for one legacy whose active member the
    caller is (``KnowledgeAccess``): confirmed, and owned by the caller, or
    prepared and in this legacy's gallery, or prepared and attached by its
    owner to a story that matches ``readable_story_filters(access)`` in this
    legacy. Like
    ``readable_story_filters`` it applies no link filters: link-shared stories
    belong to the other legacy's world.

    With ``any_gallery`` the conditions also admit an item held by the gallery
    of any other legacy the caller belongs to, so a photo another member placed
    in one legacy's gallery is readable where a story of another of the
    caller's legacies carries it (photo-intake D7).

    The owner condition is not scoped to the legacy. Callers that list one
    legacy's media also restrict to its gallery or its returned stories.
    The subqueries correlate only to ``Media``, so an outer query that also
    selects stories or attachments is not captured by them.
    """
    in_gallery = in_legacy_gallery(access.legacy_id)
    on_readable_story = (
        select(StoryAttachment.media_id)
        .join(Story, Story.id == StoryAttachment.story_id)
        .join(
            StoryLegacy,
            and_(
                StoryLegacy.story_id == Story.id,
                StoryLegacy.legacy_id == access.legacy_id,
            ),
        )
        .where(
            StoryAttachment.media_id == Media.id,
            StoryAttachment.added_by == Media.owner_id,
            *readable_story_filters(access),
        )
        .correlate(Media)
        .exists()
    )
    routes = [Media.owner_id == access.user_id, in_gallery, on_readable_story]
    if any_gallery:
        routes.append(in_member_gallery(access.user_id))
    return [
        Media.confirmed_at.is_not(None),
        prepared_or_owned_by(access.user_id),
        or_(*routes),
    ]


async def gallery_audiences(
    db: AsyncSession, media_ids: Collection[UUID]
) -> dict[UUID, list[UUID]]:
    """The legacies whose gallery holds each item, sorted by id.

    Their non-pending members read the item whatever stories it is attached to
    (D1 (a)). The audience preview names them; it decides nothing itself.
    """
    if not media_ids:
        return {}
    rows = (
        await db.execute(
            select(MediaLegacy.media_id, MediaLegacy.legacy_id).where(
                MediaLegacy.media_id.in_(list(media_ids))
            )
        )
    ).all()
    found: dict[UUID, list[UUID]] = {media_id: [] for media_id in media_ids}
    for media_id, legacy_id in rows:
        found[media_id].append(legacy_id)
    return {k: sorted(v, key=str) for k, v in found.items()}


async def can_manage_media(db: AsyncSession, media: Media, user_id: UUID) -> bool:
    """Whether the user may change the item's details, tags or people.

    The owner, or a non-pending member of a legacy whose gallery holds it.
    Read access through a story grants nothing here. Others may not manage an
    unconfirmed item, which only its owner can see. Deletion stays owner-only
    and is checked by its caller.
    """
    if media.owner_id == user_id:
        return True
    if media.confirmed_at is None or media.prepared_at is None:
        return False
    return await _is_gallery_member(db, media.id, user_id)


async def is_gallery_contributor(
    db: AsyncSession, media_id: UUID, user_id: UUID
) -> bool:
    """True when the user is ``advocate`` or above in a legacy holding the item.

    Who may ask for a photo's description (``photo-intake`` D6) when they are
    not the owner. Callers add the owner and the caller's own legacy role.
    """
    roles = (
        (
            await db.execute(
                select(LegacyMember.role)
                .join(MediaLegacy, MediaLegacy.legacy_id == LegacyMember.legacy_id)
                .where(
                    MediaLegacy.media_id == media_id,
                    LegacyMember.user_id == user_id,
                )
            )
        )
        .scalars()
        .all()
    )
    needed = ROLE_LEVELS["advocate"]
    return any(ROLE_LEVELS.get(role, 0) >= needed for role in roles)


async def require_media_manage(
    db: AsyncSession, media_id: UUID, user_id: UUID, *, surface: str = "media"
) -> Media:
    """Load a media item the user may change, or raise.

    A user who may not read the item gets 404, as from ``require_media_read``.
    A user who may read it but not change it (a reader through a story) gets
    403.
    """
    media = await require_media_read(db, media_id, user_id, surface=surface)
    if not await can_manage_media(db, media, user_id):
        logger.warning(
            "media.manage_denied",
            extra={
                "media_id": str(media.id),
                "user_id": str(user_id),
                "surface": surface,
            },
        )
        raise HTTPException(
            status_code=403, detail="Not authorized to change this media"
        )
    return media


async def require_media_owner(
    db: AsyncSession,
    media_id: UUID,
    user_id: UUID,
    *,
    surface: str = "media",
    detail: str = "Only the owner can do this",
) -> Media:
    """Load a media item the user owns, or raise.

    404 for users who may not read it, 403 with ``detail`` for readers who do
    not own it. Used for deletion, confirmation and gallery association.
    """
    media = await require_media_read(db, media_id, user_id, surface=surface)
    if media.owner_id != user_id:
        raise HTTPException(status_code=403, detail=detail)
    return media
