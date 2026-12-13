"""Service layer for legacy operations."""

import logging
from datetime import datetime, timezone
from typing import TypedDict
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..models.associations import StoryLegacy

from ..adapters.storage import get_storage_adapter
from ..models.ai_usage import AIUsageEvent
from ..models.app_state import AppState
from ..models.capture import Capture
from ..models.job import Job
from ..models.legacy import Legacy, LegacyMember
from ..models.person import Person
from ..models.question_response import QuestionResponse
from ..models.story import Story
from ..models.user import User
from ..schemas.legacy import (
    LegacyCreate,
    LegacyMemberResponse,
    LegacyResponse,
    LegacySearchResponse,
    LegacyUpdate,
)
from .capture.removal import delete_captures
from .subject_discovery import is_discoverable_subject
from .world_changes import note_change


class _ScopedCounts(TypedDict):
    all: int
    created: int
    connected: int


class _ScopedResult(TypedDict):
    items: list[LegacyResponse]
    counts: _ScopedCounts


logger = logging.getLogger(__name__)

# Role hierarchy for permission checks (new 4-tier model)
ROLE_LEVELS: dict[str, int] = {
    "creator": 4,
    "admin": 3,
    "advocate": 2,
    "admirer": 1,
}


def note_member_changed(db: AsyncSession, legacy_id: UUID, user_id: UUID) -> None:
    """Note a membership change, addressed to the member it affects."""
    note_change(
        db,
        legacy_id,
        "member.changed",
        "member",
        ref_id=user_id,
        audience_user_id=user_id,
    )


def can_manage_role(actor_role: str, target_role: str) -> bool:
    """Check if actor can manage (invite, demote, remove) target role.

    Rules:
    - Creator can manage all roles including other creators
    - Admin can manage admin, advocate, admirer
    - Advocate can manage advocate, admirer
    - Admirer cannot manage anyone
    """
    actor_level = ROLE_LEVELS.get(actor_role, 0)
    target_level = ROLE_LEVELS.get(target_role, 0)

    # Admirer cannot manage anyone
    if actor_role == "admirer":
        return False

    return actor_level >= target_level


def can_invite_role(actor_role: str, target_role: str) -> bool:
    """Check if actor can invite someone at target role level.

    Same rules as can_manage_role.
    """
    return can_manage_role(actor_role, target_role)


async def viewable_legacy_ids(
    db: AsyncSession, legacy_ids: list[UUID], viewer_id: UUID | None
) -> set[UUID]:
    """Which of ``legacy_ids`` the viewer may see now: public, or a member.

    Legacy artwork follows the legacy: a signed artwork URL is issued only to a
    viewer who may see the legacy at the time of the request. Surfaces that
    list legacies without authorizing each one (a profile page, the activity
    feed, an author's top legacies) use this before calling
    ``get_profile_image_url`` or ``get_background_image_url``.
    """
    if not legacy_ids:
        return set()
    public = select(Legacy.id).where(
        Legacy.id.in_(legacy_ids), Legacy.visibility == "public"
    )
    visible = set((await db.execute(public)).scalars().all())
    if viewer_id is not None:
        member = select(LegacyMember.legacy_id).where(
            LegacyMember.legacy_id.in_(legacy_ids),
            LegacyMember.user_id == viewer_id,
            LegacyMember.role != "pending",
        )
        visible.update((await db.execute(member)).scalars().all())
    return visible


def get_profile_image_url(legacy: Legacy) -> str | None:
    """Get the download URL for a legacy's profile image.

    The caller must already have checked that the viewer may see the legacy
    (see ``viewable_legacy_ids``). The URL expires within 300 seconds.
    """
    if not legacy.profile_image or not legacy.profile_image.storage_path:
        return None
    storage = get_storage_adapter()
    return storage.generate_download_url(legacy.profile_image.storage_path)


def get_background_image_url(legacy: Legacy) -> str | None:
    """Get the download URL for a legacy's background image.

    The caller must already have checked that the viewer may see the legacy.
    """
    if not legacy.background_image or not legacy.background_image.storage_path:
        return None
    storage = get_storage_adapter()
    return storage.generate_download_url(legacy.background_image.storage_path)


async def get_story_count(db: AsyncSession, legacy_id: UUID) -> int:
    """Get the number of stories associated with a legacy."""
    result = await db.execute(
        select(func.count(StoryLegacy.story_id)).where(
            StoryLegacy.legacy_id == legacy_id
        )
    )
    return result.scalar() or 0


async def get_story_counts(db: AsyncSession, legacy_ids: list[UUID]) -> dict[UUID, int]:
    """Get story counts for multiple legacies in a single query."""
    if not legacy_ids:
        return {}
    result = await db.execute(
        select(StoryLegacy.legacy_id, func.count(StoryLegacy.story_id))
        .where(StoryLegacy.legacy_id.in_(legacy_ids))
        .group_by(StoryLegacy.legacy_id)
    )
    counts = {row[0]: row[1] for row in result.all()}
    return {lid: counts.get(lid, 0) for lid in legacy_ids}


async def get_published_story_count(db: AsyncSession, legacy_id: UUID) -> int:
    """Get the number of published stories associated with a legacy."""
    result = await db.execute(
        select(func.count(StoryLegacy.story_id))
        .join(Story, Story.id == StoryLegacy.story_id)
        .where(StoryLegacy.legacy_id == legacy_id, Story.status == "published")
    )
    return result.scalar() or 0


async def get_published_story_counts(
    db: AsyncSession, legacy_ids: list[UUID]
) -> dict[UUID, int]:
    """Get published story counts for multiple legacies in a single query."""
    if not legacy_ids:
        return {}
    result = await db.execute(
        select(StoryLegacy.legacy_id, func.count(StoryLegacy.story_id))
        .join(Story, Story.id == StoryLegacy.story_id)
        .where(StoryLegacy.legacy_id.in_(legacy_ids), Story.status == "published")
        .group_by(StoryLegacy.legacy_id)
    )
    counts = {row[0]: row[1] for row in result.all()}
    return {lid: counts.get(lid, 0) for lid in legacy_ids}


async def get_member_count(db: AsyncSession, legacy_id: UUID) -> int:
    """Get the number of non-pending members of a legacy."""
    result = await db.execute(
        select(func.count(LegacyMember.user_id)).where(
            LegacyMember.legacy_id == legacy_id,
            LegacyMember.role != "pending",
        )
    )
    return result.scalar() or 0


async def get_member_counts(
    db: AsyncSession, legacy_ids: list[UUID]
) -> dict[UUID, int]:
    """Get non-pending member counts for multiple legacies in a single query."""
    if not legacy_ids:
        return {}
    result = await db.execute(
        select(LegacyMember.legacy_id, func.count(LegacyMember.user_id))
        .where(
            LegacyMember.legacy_id.in_(legacy_ids),
            LegacyMember.role != "pending",
        )
        .group_by(LegacyMember.legacy_id)
    )
    counts = {row[0]: row[1] for row in result.all()}
    return {lid: counts.get(lid, 0) for lid in legacy_ids}


async def check_legacy_access(
    db: AsyncSession,
    user_id: UUID,
    legacy_id: UUID,
    required_role: str = "advocate",
) -> LegacyMember:
    """Check if user has required role for legacy.

    Args:
        db: Database session
        user_id: User ID to check
        legacy_id: Legacy ID to check access for
        required_role: Minimum required role (default: "advocate")

    Returns:
        LegacyMember if authorized

    Raises:
        HTTPException: 403 if not authorized or not a member
    """
    # Find membership
    result = await db.execute(
        select(LegacyMember).where(
            LegacyMember.legacy_id == legacy_id,
            LegacyMember.user_id == user_id,
        )
    )
    member = result.scalar_one_or_none()

    if not member:
        logger.warning(
            "legacy.access_denied.not_member",
            extra={
                "user_id": str(user_id),
                "legacy_id": str(legacy_id),
            },
        )
        raise HTTPException(
            status_code=403,
            detail="Not a member of this legacy",
        )

    if member.role == "pending":
        logger.warning(
            "legacy.access_denied.pending",
            extra={
                "user_id": str(user_id),
                "legacy_id": str(legacy_id),
            },
        )
        raise HTTPException(
            status_code=403,
            detail="Membership pending approval",
        )

    # Check role hierarchy
    user_role_level = ROLE_LEVELS.get(member.role, 0)
    required_role_level = ROLE_LEVELS.get(required_role, 0)

    if user_role_level < required_role_level:
        logger.warning(
            "legacy.access_denied.insufficient_role",
            extra={
                "user_id": str(user_id),
                "legacy_id": str(legacy_id),
                "user_role": member.role,
                "required_role": required_role,
            },
        )
        raise HTTPException(
            status_code=403,
            detail=f"Requires {required_role} role",
        )

    return member


async def create_legacy(
    db: AsyncSession,
    user_id: UUID,
    data: LegacyCreate,
) -> LegacyResponse:
    """Create a new legacy.

    User automatically becomes the creator.

    Args:
        db: Database session
        user_id: User creating the legacy
        data: Legacy creation data

    Returns:
        Created legacy with creator role
    """
    # Resolve or create Person. An existing person must be the subject of a
    # legacy the caller may discover (story-told-by D5); anyone else (a teller,
    # a person tagged in a photo, a hidden private subject) answers exactly as
    # an unknown identifier does.
    if data.person_id:
        if not await is_discoverable_subject(db, user_id, data.person_id):
            raise HTTPException(status_code=404, detail="Person not found")
        person_id = data.person_id
    else:
        person = Person(
            canonical_name=data.name,
            birth_date=data.birth_date,
            death_date=data.death_date,
        )
        db.add(person)
        await db.flush()
        person_id = person.id

    # Create legacy
    legacy = Legacy(
        name=data.name,
        birth_date=data.birth_date,
        death_date=data.death_date,
        biography=data.biography,
        visibility=data.visibility,
        gender=data.gender,
        created_by=user_id,
        person_id=person_id,
    )
    db.add(legacy)
    await db.flush()  # Get the legacy ID

    # Add creator as member with creator role
    member = LegacyMember(
        legacy_id=legacy.id,
        user_id=user_id,
        role="creator",
    )
    db.add(member)
    note_member_changed(db, legacy.id, user_id)

    await db.commit()
    await db.refresh(legacy)

    logger.info(
        "legacy.created",
        extra={
            "legacy_id": str(legacy.id),
            "user_id": str(user_id),
            "legacy_name": legacy.name,
        },
    )

    # Load creator info
    result = await db.execute(select(User).where(User.id == user_id))
    creator = result.scalar_one()

    return LegacyResponse(
        id=legacy.id,
        name=legacy.name,
        birth_date=legacy.birth_date,
        death_date=legacy.death_date,
        biography=legacy.biography,
        gender=legacy.gender,
        visibility=legacy.visibility,
        created_by=legacy.created_by,
        created_at=legacy.created_at,
        updated_at=legacy.updated_at,
        creator_email=creator.email,
        creator_name=creator.name,
        current_user_role="creator",
        person_id=legacy.person_id,
        favorite_count=legacy.favorite_count or 0,
        story_count=0,
        published_story_count=0,
        member_count=1,
        invite_prompt_dismissed_at=legacy.invite_prompt_dismissed_at,
        subject_discovery_enabled=legacy.subject_discovery_enabled,
    )


async def list_user_legacies(
    db: AsyncSession,
    user_id: UUID,
) -> list[LegacyResponse]:
    """List all legacies where user is a member.

    Args:
        db: Database session
        user_id: User ID

    Returns:
        List of legacies where user has membership (not pending)
    """
    result = await db.execute(
        select(Legacy, LegacyMember.role)
        .join(LegacyMember)
        .options(
            selectinload(Legacy.creator),
            selectinload(Legacy.profile_image),
            selectinload(Legacy.background_image),
        )
        .where(
            LegacyMember.user_id == user_id,
            LegacyMember.role != "pending",
        )
        .order_by(Legacy.created_at.desc())
    )
    rows = result.all()

    legacies = [(row[0], row[1]) for row in rows]

    logger.info(
        "legacy.list",
        extra={
            "user_id": str(user_id),
            "count": len(legacies),
        },
    )

    # Batch-fetch story counts
    legacy_ids = [legacy.id for legacy, _ in legacies]
    story_counts = await get_story_counts(db, legacy_ids)
    published_story_counts = await get_published_story_counts(db, legacy_ids)
    member_counts = await get_member_counts(db, legacy_ids)

    return [
        LegacyResponse(
            id=legacy.id,
            name=legacy.name,
            birth_date=legacy.birth_date,
            death_date=legacy.death_date,
            biography=legacy.biography,
            gender=legacy.gender,
            visibility=legacy.visibility,
            created_by=legacy.created_by,
            created_at=legacy.created_at,
            updated_at=legacy.updated_at,
            creator_email=legacy.creator.email,
            creator_name=legacy.creator.name,
            current_user_role=member_role,
            person_id=legacy.person_id,
            profile_image_id=legacy.profile_image_id,
            profile_image_url=get_profile_image_url(legacy),
            background_image_id=legacy.background_image_id,
            background_image_url=get_background_image_url(legacy),
            favorite_count=legacy.favorite_count or 0,
            story_count=story_counts.get(legacy.id, 0),
            published_story_count=published_story_counts.get(legacy.id, 0),
            member_count=member_counts.get(legacy.id, 0),
            invite_prompt_dismissed_at=legacy.invite_prompt_dismissed_at,
        )
        for legacy, member_role in legacies
    ]


async def list_user_legacies_scoped(
    db: AsyncSession,
    user_id: UUID,
    scope: str = "all",
) -> _ScopedResult:
    """List legacies with scope filtering and counts.

    Scopes:
        all: all legacies where user has membership
        created: legacies user created
        connected: legacies where user is member but not creator
        favorites: user's favorited legacies

    Returns dict with 'items' (list of LegacyResponse) and 'counts'.
    """
    from app.models.favorite import UserFavorite

    # Query all member legacies (base set)
    result = await db.execute(
        select(Legacy, LegacyMember.role)
        .join(LegacyMember)
        .options(
            selectinload(Legacy.creator),
            selectinload(Legacy.profile_image),
            selectinload(Legacy.background_image),
        )
        .where(
            LegacyMember.user_id == user_id,
            LegacyMember.role != "pending",
        )
        .order_by(Legacy.created_at.desc())
    )
    rows = result.all()

    # Batch-fetch story counts
    legacy_ids = [legacy.id for legacy, _role in rows]
    story_counts = await get_story_counts(db, legacy_ids)
    published_story_counts = await get_published_story_counts(db, legacy_ids)
    member_counts = await get_member_counts(db, legacy_ids)

    # Compute counts
    all_legacies = []
    created_legacies = []
    connected_legacies = []

    for legacy, role in rows:
        resp = LegacyResponse(
            id=legacy.id,
            name=legacy.name,
            birth_date=legacy.birth_date,
            death_date=legacy.death_date,
            biography=legacy.biography,
            gender=legacy.gender,
            visibility=legacy.visibility,
            created_by=legacy.created_by,
            created_at=legacy.created_at,
            updated_at=legacy.updated_at,
            creator_email=legacy.creator.email,
            creator_name=legacy.creator.name,
            current_user_role=role,
            person_id=legacy.person_id,
            profile_image_id=legacy.profile_image_id,
            profile_image_url=get_profile_image_url(legacy),
            background_image_id=legacy.background_image_id,
            background_image_url=get_background_image_url(legacy),
            favorite_count=legacy.favorite_count or 0,
            story_count=story_counts.get(legacy.id, 0),
            published_story_count=published_story_counts.get(legacy.id, 0),
            member_count=member_counts.get(legacy.id, 0),
            invite_prompt_dismissed_at=legacy.invite_prompt_dismissed_at,
        )
        all_legacies.append(resp)
        if role == "creator":
            created_legacies.append(resp)
        else:
            connected_legacies.append(resp)

    counts: _ScopedCounts = {
        "all": len(all_legacies),
        "created": len(created_legacies),
        "connected": len(connected_legacies),
    }

    # Select items based on scope
    if scope == "created":
        items = created_legacies
    elif scope == "connected":
        items = connected_legacies
    elif scope == "favorites":
        # Query user's favorited legacy IDs
        fav_result = await db.execute(
            select(UserFavorite.entity_id).where(
                UserFavorite.user_id == user_id,
                UserFavorite.entity_type == "legacy",
            )
        )
        fav_ids = {row[0] for row in fav_result.all()}
        items = [leg for leg in all_legacies if leg.id in fav_ids]
    else:
        items = all_legacies

    logger.info(
        "legacy.list_scoped",
        extra={
            "user_id": str(user_id),
            "scope": scope,
            "count": len(items),
        },
    )

    return {"items": items, "counts": counts}


async def search_legacies_by_name(
    db: AsyncSession,
    query: str,
    user_id: UUID | None = None,
) -> list[LegacySearchResponse]:
    """Search legacies by name (case-insensitive).

    Args:
        db: Database session
        query: Search query string
        user_id: Current user ID (None if unauthenticated)

    Returns:
        List of matching legacies user can access
    """
    from sqlalchemy import or_

    # Build base query
    base_query = select(Legacy).where(Legacy.name.ilike(f"%{query}%"))

    # Apply visibility filtering
    if user_id is None:
        # Unauthenticated: only public legacies
        base_query = base_query.where(Legacy.visibility == "public")
    else:
        # Authenticated: public + private legacies user is member of
        member_subquery = (
            select(LegacyMember.legacy_id)
            .where(
                LegacyMember.user_id == user_id,
                LegacyMember.role != "pending",
            )
            .scalar_subquery()
        )
        base_query = base_query.where(
            or_(
                Legacy.visibility == "public",
                Legacy.id.in_(member_subquery),
            )
        )

    base_query = base_query.order_by(Legacy.created_at.desc()).limit(50)

    result = await db.execute(base_query)
    legacies = result.scalars().all()

    logger.info(
        "legacy.search",
        extra={
            "query": query,
            "count": len(legacies),
            "user_id": str(user_id) if user_id else None,
        },
    )

    return [
        LegacySearchResponse(
            id=legacy.id,
            name=legacy.name,
            birth_date=legacy.birth_date,
            death_date=legacy.death_date,
            created_at=legacy.created_at,
            visibility=legacy.visibility,
        )
        for legacy in legacies
    ]


async def explore_legacies(
    db: AsyncSession,
    limit: int = 20,
    user_id: UUID | None = None,
    visibility_filter: str = "all",
) -> list[LegacyResponse]:
    """Get legacies for exploration.

    Args:
        db: Database session
        limit: Maximum number of legacies to return
        user_id: Current user ID (None if unauthenticated)
        visibility_filter: Filter by visibility ('all', 'public', 'private')

    Returns:
        List of legacies with creator info
    """
    from sqlalchemy import or_

    # Build base query
    query = select(Legacy).options(
        selectinload(Legacy.creator),
        selectinload(Legacy.members).selectinload(LegacyMember.user),
        selectinload(Legacy.profile_image),
        selectinload(Legacy.background_image),
    )

    # Apply visibility filtering
    if user_id is None:
        # Unauthenticated: only public legacies
        query = query.where(Legacy.visibility == "public")
    elif visibility_filter == "public":
        # Authenticated, filter public only
        query = query.where(Legacy.visibility == "public")
    elif visibility_filter == "private":
        # Authenticated, filter private only (must be member)
        query = query.join(LegacyMember).where(
            Legacy.visibility == "private",
            LegacyMember.user_id == user_id,
            LegacyMember.role != "pending",
        )
    else:
        # 'all': public legacies + private legacies user is member of
        # Use subquery to check membership for private legacies
        member_subquery = (
            select(LegacyMember.legacy_id)
            .where(
                LegacyMember.user_id == user_id,
                LegacyMember.role != "pending",
            )
            .scalar_subquery()
        )
        query = query.where(
            or_(
                Legacy.visibility == "public",
                Legacy.id.in_(member_subquery),
            )
        )

    query = query.order_by(Legacy.created_at.desc()).limit(limit)

    result = await db.execute(query)
    legacies = result.scalars().unique().all()

    logger.info(
        "legacy.explore",
        extra={
            "count": len(legacies),
            "user_id": str(user_id) if user_id else None,
            "visibility_filter": visibility_filter,
        },
    )

    # Batch-fetch story counts
    legacy_ids = [legacy.id for legacy in legacies]
    story_counts = await get_story_counts(db, legacy_ids)
    published_story_counts = await get_published_story_counts(db, legacy_ids)
    member_counts = await get_member_counts(db, legacy_ids)

    return [
        LegacyResponse(
            id=legacy.id,
            name=legacy.name,
            birth_date=legacy.birth_date,
            death_date=legacy.death_date,
            biography=legacy.biography,
            gender=legacy.gender,
            visibility=legacy.visibility,
            created_by=legacy.created_by,
            created_at=legacy.created_at,
            updated_at=legacy.updated_at,
            creator_email=legacy.creator.email if legacy.creator else None,
            creator_name=legacy.creator.name if legacy.creator else None,
            members=[
                LegacyMemberResponse(
                    user_id=member.user_id,
                    email=member.user.email if member.user else "",
                    name=member.user.name if member.user else "",
                    username=member.user.username if member.user else "",
                    avatar_url=member.user.avatar_url if member.user else None,
                    role=member.role,
                    joined_at=member.joined_at,
                )
                for member in legacy.members
                if member.role != "pending"
            ]
            if legacy.members
            else [],
            current_user_role="admirer",
            person_id=legacy.person_id,
            profile_image_id=legacy.profile_image_id,
            profile_image_url=get_profile_image_url(legacy),
            background_image_id=legacy.background_image_id,
            background_image_url=get_background_image_url(legacy),
            favorite_count=legacy.favorite_count or 0,
            story_count=story_counts.get(legacy.id, 0),
            published_story_count=published_story_counts.get(legacy.id, 0),
            member_count=member_counts.get(legacy.id, 0),
            invite_prompt_dismissed_at=legacy.invite_prompt_dismissed_at,
        )
        for legacy in legacies
    ]


async def get_legacy_public(
    db: AsyncSession,
    legacy_id: UUID,
) -> LegacyResponse:
    """Get legacy details for public viewing (no auth required).

    Only returns public legacies. Private legacies return 404.

    Args:
        db: Database session
        legacy_id: Legacy ID

    Returns:
        Legacy details with members

    Raises:
        HTTPException: 404 if not found or if legacy is private
    """
    # Load legacy with creator and members (only if public)
    result = await db.execute(
        select(Legacy)
        .options(
            selectinload(Legacy.creator),
            selectinload(Legacy.members).selectinload(LegacyMember.user),
            selectinload(Legacy.profile_image),
            selectinload(Legacy.background_image),
        )
        .where(Legacy.id == legacy_id, Legacy.visibility == "public")
    )
    legacy = result.scalar_one_or_none()

    if not legacy:
        logger.warning(
            "legacy.not_found.public",
            extra={
                "legacy_id": str(legacy_id),
            },
        )
        raise HTTPException(
            status_code=404,
            detail="Legacy not found",
        )

    logger.info(
        "legacy.detail.public",
        extra={
            "legacy_id": str(legacy_id),
        },
    )

    # Build member responses
    members = [
        LegacyMemberResponse(
            user_id=member.user_id,
            email=member.user.email if member.user else "",
            name=member.user.name if member.user else "",
            username=member.user.username if member.user else "",
            avatar_url=member.user.avatar_url if member.user else None,
            role=member.role,
            joined_at=member.joined_at,
        )
        for member in legacy.members
        if member.role != "pending"
    ]

    story_count = await get_story_count(db, legacy.id)
    published_story_count = await get_published_story_count(db, legacy.id)
    member_count = await get_member_count(db, legacy.id)

    return LegacyResponse(
        id=legacy.id,
        name=legacy.name,
        birth_date=legacy.birth_date,
        death_date=legacy.death_date,
        biography=legacy.biography,
        gender=legacy.gender,
        visibility=legacy.visibility,
        created_by=legacy.created_by,
        created_at=legacy.created_at,
        updated_at=legacy.updated_at,
        creator_email=legacy.creator.email if legacy.creator else None,
        creator_name=legacy.creator.name if legacy.creator else None,
        members=members,
        current_user_role="admirer",
        person_id=legacy.person_id,
        profile_image_id=legacy.profile_image_id,
        profile_image_url=get_profile_image_url(legacy),
        background_image_id=legacy.background_image_id,
        background_image_url=get_background_image_url(legacy),
        favorite_count=legacy.favorite_count or 0,
        story_count=story_count,
        published_story_count=published_story_count,
        member_count=member_count,
        invite_prompt_dismissed_at=legacy.invite_prompt_dismissed_at,
    )


async def get_legacy_detail(
    db: AsyncSession,
    user_id: UUID,
    legacy_id: UUID,
) -> LegacyResponse:
    """Get legacy details.

    User must be a member to access.

    Args:
        db: Database session
        user_id: Requesting user ID
        legacy_id: Legacy ID

    Returns:
        Legacy details with members

    Raises:
        HTTPException: 404 if not found, 403 if not authorized
    """
    # Check access (must be member)
    await check_legacy_access(db, user_id, legacy_id, required_role="admirer")

    # Load legacy with creator and members
    result = await db.execute(
        select(Legacy)
        .options(
            selectinload(Legacy.creator),
            selectinload(Legacy.members).selectinload(LegacyMember.user),
            selectinload(Legacy.profile_image),
            selectinload(Legacy.background_image),
        )
        .where(Legacy.id == legacy_id)
    )
    legacy = result.scalar_one_or_none()

    if not legacy:
        logger.warning(
            "legacy.not_found",
            extra={
                "legacy_id": str(legacy_id),
                "user_id": str(user_id),
            },
        )
        raise HTTPException(
            status_code=404,
            detail="Legacy not found",
        )

    logger.info(
        "legacy.detail",
        extra={
            "legacy_id": str(legacy_id),
            "user_id": str(user_id),
        },
    )

    # Build member responses
    members = [
        LegacyMemberResponse(
            user_id=member.user_id,
            email=member.user.email,
            name=member.user.name,
            username=member.user.username,
            avatar_url=member.user.avatar_url,
            role=member.role,
            joined_at=member.joined_at,
        )
        for member in legacy.members
    ]

    story_count = await get_story_count(db, legacy.id)
    published_story_count = await get_published_story_count(db, legacy.id)
    member_count = await get_member_count(db, legacy.id)

    # Determine actual role for the requesting user
    user_role = "admirer"
    for member in legacy.members:
        if member.user_id == user_id:
            user_role = member.role
            break

    return LegacyResponse(
        id=legacy.id,
        name=legacy.name,
        birth_date=legacy.birth_date,
        death_date=legacy.death_date,
        biography=legacy.biography,
        gender=legacy.gender,
        visibility=legacy.visibility,
        created_by=legacy.created_by,
        created_at=legacy.created_at,
        updated_at=legacy.updated_at,
        creator_email=legacy.creator.email,
        creator_name=legacy.creator.name,
        members=members,
        current_user_role=user_role,
        person_id=legacy.person_id,
        subject_discovery_enabled=(
            legacy.subject_discovery_enabled if user_role == "creator" else None
        ),
        profile_image_id=legacy.profile_image_id,
        profile_image_url=get_profile_image_url(legacy),
        background_image_id=legacy.background_image_id,
        background_image_url=get_background_image_url(legacy),
        favorite_count=legacy.favorite_count or 0,
        story_count=story_count,
        published_story_count=published_story_count,
        member_count=member_count,
        invite_prompt_dismissed_at=legacy.invite_prompt_dismissed_at,
    )


async def update_legacy(
    db: AsyncSession,
    user_id: UUID,
    legacy_id: UUID,
    data: LegacyUpdate,
) -> LegacyResponse:
    """Update a legacy.

    Only creator can update.

    Args:
        db: Database session
        user_id: User updating the legacy
        legacy_id: Legacy ID
        data: Update data

    Returns:
        Updated legacy

    Raises:
        HTTPException: 403 if not authorized, 404 if not found
    """
    # Check creator access
    await check_legacy_access(db, user_id, legacy_id, required_role="creator")

    # Load legacy
    result = await db.execute(
        select(Legacy)
        .options(
            selectinload(Legacy.creator),
            selectinload(Legacy.profile_image),
            selectinload(Legacy.background_image),
        )
        .where(Legacy.id == legacy_id)
    )
    legacy = result.scalar_one_or_none()

    if not legacy:
        raise HTTPException(
            status_code=404,
            detail="Legacy not found",
        )

    # Update fields
    if data.name is not None:
        if data.name != legacy.name:
            note_change(db, legacy_id, "legacy.updated", "legacy", ref_id=legacy_id)
        legacy.name = data.name
    if data.birth_date is not None:
        legacy.birth_date = data.birth_date
    if data.death_date is not None:
        legacy.death_date = data.death_date
    if data.biography is not None:
        legacy.biography = data.biography
    if data.visibility is not None:
        legacy.visibility = data.visibility
    if "gender" in data.model_fields_set:
        legacy.gender = data.gender
    # Subject discovery is not in any member's World view (it shares only the
    # subject's name and years with other families' matching), so it notes no
    # change.
    discovery_changed = (
        data.subject_discovery_enabled is not None
        and data.subject_discovery_enabled != legacy.subject_discovery_enabled
    )
    if data.subject_discovery_enabled is not None:
        legacy.subject_discovery_enabled = data.subject_discovery_enabled

    legacy.updated_at = datetime.now(timezone.utc)

    await db.commit()
    await db.refresh(legacy)

    logger.info(
        "legacy.updated",
        extra={
            "legacy_id": str(legacy_id),
            "user_id": str(user_id),
        },
    )
    if discovery_changed:
        logger.info(
            "legacy.subject_discovery_changed",
            extra={
                "legacy_id": str(legacy_id),
                "user_id": str(user_id),
                "enabled": legacy.subject_discovery_enabled,
            },
        )

    story_count = await get_story_count(db, legacy.id)
    published_story_count = await get_published_story_count(db, legacy.id)
    member_count = await get_member_count(db, legacy.id)

    return LegacyResponse(
        id=legacy.id,
        name=legacy.name,
        birth_date=legacy.birth_date,
        death_date=legacy.death_date,
        biography=legacy.biography,
        gender=legacy.gender,
        visibility=legacy.visibility,
        created_by=legacy.created_by,
        created_at=legacy.created_at,
        updated_at=legacy.updated_at,
        creator_email=legacy.creator.email,
        creator_name=legacy.creator.name,
        current_user_role="creator",
        person_id=legacy.person_id,
        subject_discovery_enabled=legacy.subject_discovery_enabled,
        profile_image_id=legacy.profile_image_id,
        profile_image_url=get_profile_image_url(legacy),
        background_image_id=legacy.background_image_id,
        background_image_url=get_background_image_url(legacy),
        favorite_count=legacy.favorite_count or 0,
        story_count=story_count,
        published_story_count=published_story_count,
        member_count=member_count,
        invite_prompt_dismissed_at=legacy.invite_prompt_dismissed_at,
    )


async def delete_legacy(
    db: AsyncSession,
    user_id: UUID,
    legacy_id: UUID,
) -> dict[str, str]:
    """Delete a legacy.

    Only creator can delete.

    Args:
        db: Database session
        user_id: User deleting the legacy
        legacy_id: Legacy ID

    Returns:
        Success message

    Raises:
        HTTPException: 403 if not authorized, 404 if not found
    """
    # Check creator access
    await check_legacy_access(db, user_id, legacy_id, required_role="creator")

    # Load legacy
    result = await db.execute(select(Legacy).where(Legacy.id == legacy_id))
    legacy = result.scalar_one_or_none()

    if not legacy:
        raise HTTPException(
            status_code=404,
            detail="Legacy not found",
        )

    legacy_name = legacy.name

    # Delete (cascade will handle members). App state is cleared explicitly
    # as well, so it does not depend on the database enforcing the cascade.
    await db.execute(delete(AppState).where(AppState.legacy_id == legacy_id))
    await db.execute(
        delete(QuestionResponse).where(QuestionResponse.legacy_id == legacy_id)
    )
    # Captures and jobs for the legacy go with it; usage records on it stay
    # without the legacy (page-to-story D7, D8). Explicit for the same reason.
    await delete_captures(db, Capture.legacy_id == legacy_id)
    await db.execute(delete(Job).where(Job.legacy_id == legacy_id))
    await db.execute(
        update(AIUsageEvent)
        .where(AIUsageEvent.legacy_id == legacy_id)
        .values(legacy_id=None)
    )
    await db.delete(legacy)
    await db.commit()

    logger.info(
        "legacy.deleted",
        extra={
            "legacy_id": str(legacy_id),
            "user_id": str(user_id),
        },
    )

    return {"message": "Legacy deleted", "name": legacy_name}


async def remove_legacy_member(
    db: AsyncSession,
    remover_user_id: UUID,
    legacy_id: UUID,
    user_id: UUID,
) -> dict[str, str]:
    """Remove a member from a legacy.

    Only creator can remove members.

    Args:
        db: Database session
        remover_user_id: User removing the member (must be creator)
        legacy_id: Legacy ID
        user_id: User being removed

    Returns:
        Success message

    Raises:
        HTTPException: 403 if not authorized, 404 if member not found, 400 if trying to remove creator
    """
    # Check remover has creator role
    await check_legacy_access(db, remover_user_id, legacy_id, required_role="creator")

    # Find membership
    result = await db.execute(
        select(LegacyMember).where(
            LegacyMember.legacy_id == legacy_id,
            LegacyMember.user_id == user_id,
        )
    )
    member = result.scalar_one_or_none()

    if not member:
        raise HTTPException(
            status_code=404,
            detail="Member not found",
        )

    # Cannot remove creator
    if member.role == "creator":
        raise HTTPException(
            status_code=400,
            detail="Cannot remove legacy creator",
        )

    # Remove member
    await db.delete(member)
    note_member_changed(db, legacy_id, user_id)
    await db.commit()

    logger.info(
        "legacy.member_removed",
        extra={
            "legacy_id": str(legacy_id),
            "user_id": str(user_id),
            "remover_id": str(remover_user_id),
        },
    )

    return {"message": "Member removed"}


async def dismiss_invite_prompt(
    db: AsyncSession,
    user_id: UUID,
    legacy_id: UUID,
) -> None:
    """Dismiss the invite-moment prompt for a legacy.

    Any non-pending member may dismiss the prompt. Dismissal is legacy-scoped
    (not per-user): once set, the prompt never reappears for any member of
    that legacy. Idempotent - dismissing an already-dismissed prompt is a
    no-op.

    Args:
        db: Database session
        user_id: User dismissing the prompt (must be a non-pending member)
        legacy_id: Legacy ID

    Raises:
        HTTPException: 403 if not a member, 404 if legacy not found
    """
    # Any non-pending member may dismiss
    await check_legacy_access(db, user_id, legacy_id, required_role="admirer")

    result = await db.execute(select(Legacy).where(Legacy.id == legacy_id))
    legacy = result.scalar_one_or_none()

    if not legacy:
        raise HTTPException(
            status_code=404,
            detail="Legacy not found",
        )

    if legacy.invite_prompt_dismissed_at is None:
        legacy.invite_prompt_dismissed_at = datetime.now(timezone.utc)
        await db.commit()

        logger.info(
            "legacy.invite_prompt_dismissed",
            extra={
                "legacy_id": str(legacy_id),
                "user_id": str(user_id),
            },
        )
