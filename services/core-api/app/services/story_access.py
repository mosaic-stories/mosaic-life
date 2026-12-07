"""Shared story authorization policy for story-scoped surfaces."""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from opentelemetry import trace
from sqlalchemy import and_, exists, or_, select
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from app.models.associations import StoryLegacy
from app.models.legacy import LegacyMember
from app.models.legacy_link import LegacyLink, LegacyLinkShare
from app.models.story import Story
from app.observability.metrics import AUTHZ_DECISIONS
from app.schemas.retrieval import LinkedLegacyFilter

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.authz")

ACTIVE_ROLES = {"creator", "admin", "advocate", "admirer"}


async def require_story_read_access(
    db: AsyncSession,
    story_id: UUID,
    user_id: UUID,
    *,
    load_legacy_associations: bool = True,
) -> Story:
    """Load story and enforce visibility-based read access.

    WARNING: this is a READ-only gate. It must never be the sole gate on an
    endpoint that mutates story-owned state — use `require_story_write_access`
    for that case instead.

    `load_legacy_associations` eager-loads `story.legacy_associations` for
    callers that need it afterward (e.g. to resolve the primary legacy).
    The visibility check itself never depends on it being eager-loaded
    (see `_can_read_story`'s private-visibility branch), so callers that
    don't touch the relationship on the returned `Story` can pass `False`
    to skip an unneeded query.
    """
    query = select(Story).where(Story.id == story_id)
    if load_legacy_associations:
        query = query.options(selectinload(Story.legacy_associations))
    result = await db.execute(query)
    story = result.scalar_one_or_none()

    if not story:
        raise HTTPException(status_code=404, detail="Story not found")

    if story.status == "draft" and story.author_id != user_id:
        raise HTTPException(status_code=404, detail="Story not found")

    allowed, _reason = await can_read_story(db=db, story=story, user_id=user_id)
    if allowed:
        return story

    raise HTTPException(status_code=403, detail="Not authorized to view this story")


async def require_story_write_access(
    db: AsyncSession,
    story_id: UUID,
    user_id: UUID,
    *,
    action: str = "modify",
    load_legacy_associations: bool = True,
) -> Story:
    """Load a story and enforce author-only write access.

    Composes `require_story_read_access` first, so draft-existence hiding
    and read denials are identical to every read surface, then enforces the
    story-access spec's author-only editing rule on top.

    `load_legacy_associations` is forwarded to the read gate — pass `False`
    when the caller won't touch `story.legacy_associations` afterward, to
    skip the eager-load query (the author-only check itself never needs it).
    """
    story = await require_story_read_access(
        db=db,
        story_id=story_id,
        user_id=user_id,
        load_legacy_associations=load_legacy_associations,
    )
    allowed, _reason = await can_write_story(
        story=story, user_id=user_id, action=action
    )
    if not allowed:
        raise HTTPException(
            status_code=403, detail=f"Only the story author can {action} this story"
        )
    return story


def allowed_visibilities(role: str | None) -> list[str]:
    """Return story visibilities a role may see in a legacy-scoped surface."""
    if role in ACTIVE_ROLES:
        return ["public", "private", "personal"]
    return ["public"]


async def get_linked_legacy_filters(
    db: AsyncSession,
    legacy_id: UUID,
) -> list[LinkedLegacyFilter]:
    """Return active linked legacy filters for stories shared into a legacy."""
    result = await db.execute(
        select(LegacyLink).where(
            LegacyLink.status == "active",
            or_(
                LegacyLink.requester_legacy_id == legacy_id,
                LegacyLink.target_legacy_id == legacy_id,
            ),
        )
    )
    links = result.scalars().all()
    filters: list[LinkedLegacyFilter] = []

    for link in links:
        if link.requester_legacy_id == legacy_id:
            linked_legacy_id = link.target_legacy_id
            share_mode = link.target_share_mode
        else:
            linked_legacy_id = link.requester_legacy_id
            share_mode = link.requester_share_mode

        if share_mode == "all":
            filters.append(
                LinkedLegacyFilter(
                    legacy_id=linked_legacy_id,
                    share_mode="all",
                    story_ids=[],
                )
            )
            continue

        shares_result = await db.execute(
            select(LegacyLinkShare).where(
                LegacyLinkShare.legacy_link_id == link.id,
                LegacyLinkShare.source_legacy_id == linked_legacy_id,
                LegacyLinkShare.resource_type == "story",
            )
        )
        story_ids = [share.resource_id for share in shares_result.scalars().all()]
        if story_ids:
            filters.append(
                LinkedLegacyFilter(
                    legacy_id=linked_legacy_id,
                    share_mode="selective",
                    story_ids=story_ids,
                )
            )

    return filters


async def can_read_story(
    db: AsyncSession, story: Story, user_id: UUID
) -> tuple[bool, str]:
    """Return whether a user may read a story and the deciding reason."""
    with tracer.start_as_current_span("authz.can_read_story") as span:
        span.set_attribute("story_id", str(story.id))
        span.set_attribute("user_id", str(user_id))

        allowed, reason = await _can_read_story(db, story, user_id)
        decision = "allow" if allowed else "deny"
        span.set_attribute("decision", decision)
        span.set_attribute("reason", reason)
        AUTHZ_DECISIONS.labels(
            decision=decision, reason=reason, service="core-api"
        ).inc()

        if not allowed:
            logger.warning(
                "authz.access_denied",
                extra={
                    "user_id": str(user_id),
                    "story_id": str(story.id),
                    "visibility": story.visibility,
                    "reason": reason,
                },
            )

        return allowed, reason


async def can_write_story(
    story: Story, user_id: UUID, *, action: str = "modify"
) -> tuple[bool, str]:
    """Return whether a user may write (mutate) a story and the deciding reason."""
    with tracer.start_as_current_span("authz.can_write_story") as span:
        span.set_attribute("story_id", str(story.id))
        span.set_attribute("user_id", str(user_id))
        span.set_attribute("action", action)

        allowed = story.author_id == user_id
        reason = "author" if allowed else "not_author"
        decision = "allow" if allowed else "deny"
        span.set_attribute("decision", decision)
        span.set_attribute("reason", reason)
        AUTHZ_DECISIONS.labels(
            decision=decision, reason=reason, service="core-api"
        ).inc()

        if not allowed:
            logger.warning(
                "authz.write_denied",
                extra={
                    "user_id": str(user_id),
                    "story_id": str(story.id),
                    "author_id": str(story.author_id),
                    "action": action,
                    "visibility": story.visibility,
                    "status": story.status,
                },
            )

        return allowed, reason


async def _can_read_story(
    db: AsyncSession, story: Story, user_id: UUID
) -> tuple[bool, str]:
    if story.visibility == "public":
        return True, "public"

    if story.visibility == "personal":
        return (
            story.author_id == user_id,
            "author" if story.author_id == user_id else "denied",
        )

    if story.visibility == "private":
        if story.author_id == user_id:
            return True, "author"

        # Queried directly rather than via `story.legacy_associations` so
        # this branch works whether or not the caller eager-loaded that
        # relationship (see `load_legacy_associations` on the read/write
        # gates — most write-only callers skip the eager load entirely).
        legacy_ids_result = await db.execute(
            select(StoryLegacy.legacy_id).where(StoryLegacy.story_id == story.id)
        )
        story_legacy_ids = list(legacy_ids_result.scalars().all())
        if not story_legacy_ids:
            return False, "denied"

        result = await db.execute(
            select(LegacyMember).where(
                LegacyMember.user_id == user_id,
                LegacyMember.legacy_id.in_(story_legacy_ids),
                LegacyMember.role.in_(ACTIVE_ROLES),
            )
        )
        if result.scalars().first() is not None:
            return True, "member"

        user_legacy_result = await db.execute(
            select(LegacyMember.legacy_id).where(
                LegacyMember.user_id == user_id,
                LegacyMember.role.in_(ACTIVE_ROLES),
            )
        )
        user_legacy_ids = user_legacy_result.scalars().all()
        for user_legacy_id in user_legacy_ids:
            filters = await get_linked_legacy_filters(db, user_legacy_id)
            for link_filter in filters:
                if link_filter.legacy_id not in story_legacy_ids:
                    continue
                if link_filter.share_mode == "all" or story.id in link_filter.story_ids:
                    return True, "link_share"

    return False, "denied"


def link_shares_story(
    member: Any,
    link: Any,
    story_legacy: Any,
    story_id: Any,
    *correlate_also: Any,
) -> ColumnElement[bool]:
    """Condition: an active ``link`` shares the story with ``member``'s legacy.

    ``member`` (a ``LegacyMember`` alias), ``link`` (a ``LegacyLink`` alias) and
    ``story_legacy`` (a ``StoryLegacy`` alias) are FROM entries of the
    enclosing query; ``story_id`` is the story's id column there. True when
    the link is active, joins the member's legacy to ``story_legacy``'s legacy
    on either side, and that story side shares ``all`` or shares this story.
    The member's role is left to the caller. The link rule of
    ``story_readable_by``; ``correlate_also`` names any further enclosing
    entity ``story_id`` comes from (``Story`` there).
    """
    share = aliased(LegacyLinkShare)
    shared_by_story_side = (
        exists()
        .where(
            share.legacy_link_id == link.id,
            share.source_legacy_id == story_legacy.legacy_id,
            share.resource_type == "story",
            share.resource_id == story_id,
        )
        .correlate(link, story_legacy, *correlate_also)
    )
    return and_(
        link.status == "active",
        or_(
            and_(
                link.requester_legacy_id == member.legacy_id,
                link.target_legacy_id == story_legacy.legacy_id,
                or_(link.target_share_mode == "all", shared_by_story_side),
            ),
            and_(
                link.target_legacy_id == member.legacy_id,
                link.requester_legacy_id == story_legacy.legacy_id,
                or_(link.requester_share_mode == "all", shared_by_story_side),
            ),
        ),
    )


def story_readable_by(user_id: UUID | None) -> ColumnElement[bool]:
    """Condition on ``Story``: the user may read the story now.

    The SQL form of ``require_story_read_access`` (``_can_read_story`` plus its
    draft rule), for surfaces that hold story references across legacies, such
    as favorites and activity, and must re-check them in one query rather than
    one per story. Keep the two in step: ``tests/test_story_readable_by.py``
    compares them case by case.

    - public: anyone; personal: the author only;
    - private: the author, an active member of any of the story's legacies, or
      an active member of a legacy an active link joins to one of the story's
      legacies when that side shares ``all`` or shares this story;
    - a draft: the author only.

    Anonymous viewers read published public stories only.
    """
    if user_id is None:
        return and_(Story.visibility == "public", Story.status == "published")

    story_legacy = aliased(StoryLegacy)
    member = aliased(LegacyMember)
    link = aliased(LegacyLink)

    via_membership = (
        exists()
        .where(
            story_legacy.story_id == Story.id,
            member.legacy_id == story_legacy.legacy_id,
            member.user_id == user_id,
            member.role.in_(ACTIVE_ROLES),
        )
        .correlate(Story)
    )

    via_link = (
        exists()
        .where(
            story_legacy.story_id == Story.id,
            member.user_id == user_id,
            member.role.in_(ACTIVE_ROLES),
            link_shares_story(member, link, story_legacy, Story.id, Story),
        )
        .correlate(Story)
    )

    return and_(
        or_(Story.status == "published", Story.author_id == user_id),
        or_(
            Story.visibility == "public",
            and_(Story.visibility == "personal", Story.author_id == user_id),
            and_(
                Story.visibility == "private",
                or_(Story.author_id == user_id, via_membership, via_link),
            ),
        ),
    )


def visible_stories_criteria(
    user_id: UUID,
    *,
    legacy_id: UUID | None,
    membership_role: str | None,
    link_filters: list[LinkedLegacyFilter],
) -> ColumnElement[bool]:
    """Build SQLAlchemy criteria for stories visible in list-style surfaces."""
    with tracer.start_as_current_span("authz.visibility_criteria") as span:
        span.set_attribute("legacy_id", str(legacy_id) if legacy_id else "")
        span.set_attribute("role", membership_role or "")
        span.set_attribute("link_filter_count", len(link_filters))

        direct_visibilities = [
            v for v in allowed_visibilities(membership_role) if v != "personal"
        ]
        clauses: list[ColumnElement[bool]] = [
            Story.visibility.in_(direct_visibilities),
            and_(Story.visibility == "personal", Story.author_id == user_id),
        ]

        for link_filter in link_filters:
            if link_filter.share_mode == "all":
                clauses.append(
                    and_(
                        StoryLegacy.legacy_id == link_filter.legacy_id,
                        Story.visibility.in_(["public", "private"]),
                    )
                )
            elif link_filter.story_ids:
                clauses.append(
                    and_(
                        Story.id.in_(link_filter.story_ids),
                        Story.visibility.in_(["public", "private"]),
                    )
                )

        return or_(*clauses)
