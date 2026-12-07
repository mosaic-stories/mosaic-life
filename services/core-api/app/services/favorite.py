"""Favorite service — toggle, batch check, and list favorites."""

import logging
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import case, func, not_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.associations import MediaLegacy, StoryLegacy
from ..models.favorite import UserFavorite
from ..models.legacy import Legacy
from ..models.media import Media
from ..models.story import Story
from .activity import references_unreadable
from .media_access import can_read_media, require_media_read
from .subject_discovery import legacy_known_to

logger = logging.getLogger(__name__)

# Sentinel summary for a favorited media item the user may no longer read.
_UNREADABLE: dict[str, Any] = {}

# Map entity_type to SQLAlchemy model
ENTITY_MODEL_MAP: dict[str, type] = {
    "story": Story,
    "legacy": Legacy,
    "media": Media,
}


async def _get_entity(
    db: AsyncSession,
    entity_type: str,
    entity_id: UUID,
) -> Any:
    """Load entity by type and id, or raise 404."""
    model = ENTITY_MODEL_MAP.get(entity_type)
    if not model:
        raise HTTPException(
            status_code=400, detail=f"Invalid entity_type: {entity_type}"
        )

    result: Any = await db.execute(select(model).where(model.id == entity_id))  # type: ignore[attr-defined]
    entity = result.scalar_one_or_none()
    if not entity:
        raise HTTPException(status_code=404, detail=f"{entity_type} not found")
    return entity


async def toggle_favorite(
    db: AsyncSession,
    user_id: UUID,
    entity_type: str,
    entity_id: UUID,
) -> dict[str, Any]:
    """Toggle a favorite on/off. Returns {favorited: bool, favorite_count: int}.

    Media follows the media read rule: an item the user may not read answers
    404, as on every other media surface.
    """
    if entity_type == "media":
        await require_media_read(db, entity_id, user_id, surface="favorite")
    entity = await _get_entity(db, entity_type, entity_id)

    # Check if already favorited
    result = await db.execute(
        select(UserFavorite).where(
            UserFavorite.user_id == user_id,
            UserFavorite.entity_type == entity_type,
            UserFavorite.entity_id == entity_id,
        )
    )
    existing = result.scalar_one_or_none()

    model = ENTITY_MODEL_MAP[entity_type]

    if existing:
        # Remove favorite
        await db.delete(existing)
        # Atomic DB-side decrement: CASE WHEN > 0 THEN count-1 ELSE 0 END
        await db.execute(
            update(model)
            .where(model.id == entity_id)  # type: ignore[attr-defined]
            .values(
                favorite_count=case(
                    (model.favorite_count > 0, model.favorite_count - 1),  # type: ignore[attr-defined]
                    else_=0,
                )
            )
        )
        favorited = False
    else:
        # Add favorite — UniqueConstraint handles concurrent duplicates
        favorite = UserFavorite(
            user_id=user_id,
            entity_type=entity_type,
            entity_id=entity_id,
        )
        db.add(favorite)
        try:
            await db.flush()
        except IntegrityError:
            # Concurrent insert already created the row — rollback and return
            await db.rollback()
            entity = await _get_entity(db, entity_type, entity_id)
            return {"favorited": True, "favorite_count": entity.favorite_count or 0}
        # Atomic DB-side increment: SET favorite_count = favorite_count + 1
        await db.execute(
            update(model)
            .where(model.id == entity_id)  # type: ignore[attr-defined]
            .values(favorite_count=model.favorite_count + 1)  # type: ignore[attr-defined]
        )
        favorited = True

    await db.commit()
    # Expire the cached entity so refresh fetches the DB-side computed value
    await db.refresh(entity)

    logger.info(
        "favorite.toggled",
        extra={
            "user_id": str(user_id),
            "entity_type": entity_type,
            "entity_id": str(entity_id),
            "favorited": favorited,
            "favorite_count": entity.favorite_count,
        },
    )

    return {"favorited": favorited, "favorite_count": entity.favorite_count}


async def batch_check_favorites(
    db: AsyncSession,
    user_id: UUID,
    entity_type: str,
    entity_ids: list[UUID],
) -> dict[str, bool]:
    """Check which entities the user has favorited. Returns {entity_id: bool}."""
    if not entity_ids:
        return {}

    result = await db.execute(
        select(UserFavorite.entity_id).where(
            UserFavorite.user_id == user_id,
            UserFavorite.entity_type == entity_type,
            UserFavorite.entity_id.in_(entity_ids),
        )
    )
    favorited_ids = {str(row[0]) for row in result.all()}

    return {str(eid): str(eid) in favorited_ids for eid in entity_ids}


async def list_favorites(
    db: AsyncSession,
    user_id: UUID,
    entity_type: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    """List user's favorites with entity metadata.

    A favorited story or legacy the user may no longer read (removed from the
    legacy, a story narrowed to private or personal or turned back into a
    draft, a legacy made private) is left out before the page is cut and is
    not counted in ``total`` (``references_unreadable``). Its row is kept, so
    the favorite returns when access does. Media the user may no longer read
    is hidden the same way, item by item. Summaries are loaded once per entity
    type, whatever the page size.
    """
    base_filter = [
        UserFavorite.user_id == user_id,
        not_(
            references_unreadable(
                UserFavorite.entity_type, UserFavorite.entity_id, user_id
            )
        ),
    ]
    if entity_type:
        base_filter.append(UserFavorite.entity_type == entity_type)

    # Get true total count
    count_result = await db.execute(
        select(func.count()).select_from(UserFavorite).where(*base_filter)
    )
    total: int = count_result.scalar_one()

    # Fetch paginated favorites
    query = (
        select(UserFavorite)
        .where(*base_filter)
        .order_by(UserFavorite.created_at.desc())
        .offset(offset)
        .limit(limit)
    )
    result = await db.execute(query)
    favorites = result.scalars().all()

    summaries = await _load_summaries(db, favorites, user_id)
    items: list[dict[str, Any]] = []
    orphan_found = False
    for fav in favorites:
        entity_data = summaries.get((fav.entity_type, fav.entity_id))
        if entity_data is _UNREADABLE:
            # Media the user may no longer read: hide it, but keep the
            # favorite in case access returns.
            continue
        if entity_data is not None:
            items.append(
                {
                    "id": fav.id,
                    "entity_type": fav.entity_type,
                    "entity_id": fav.entity_id,
                    "created_at": fav.created_at,
                    "entity": entity_data,
                }
            )
        else:
            # Orphaned favorite — entity was deleted. Clean up lazily.
            await db.delete(fav)
            orphan_found = True

    if orphan_found:
        await db.commit()
        # Recount after orphan cleanup so total stays consistent
        count_result2 = await db.execute(
            select(func.count()).select_from(UserFavorite).where(*base_filter)
        )
        total = count_result2.scalar_one()

    return {"items": items, "total": total}


async def _load_summaries(
    db: AsyncSession,
    favorites: Sequence[UserFavorite],
    user_id: UUID,
) -> dict[tuple[str, UUID], dict[str, Any]]:
    """Minimal summaries of the favorited entities, keyed by (type, id).

    A deleted entity has no entry; media the user may not read maps to
    ``_UNREADABLE``. Stories and legacies are loaded in one query per type (the
    list query has already left out those the user may not read). Media keeps
    its per-item ``can_read_media`` check.
    """
    ids_by_type: dict[str, list[UUID]] = {}
    for fav in favorites:
        ids_by_type.setdefault(fav.entity_type, []).append(fav.entity_id)
    summaries: dict[tuple[str, UUID], dict[str, Any]] = {}

    story_ids = ids_by_type.get("story")
    if story_ids:
        stories = (
            (await db.execute(select(Story).where(Story.id.in_(story_ids))))
            .scalars()
            .all()
        )
        # Route through the first legacy the user may know (``legacy_known_to``),
        # never through a private legacy they are not a member of.
        routes = await db.execute(
            select(StoryLegacy.story_id, StoryLegacy.legacy_id)
            .join(Legacy, Legacy.id == StoryLegacy.legacy_id)
            .where(StoryLegacy.story_id.in_(story_ids), legacy_known_to(user_id))
            .order_by(StoryLegacy.story_id, StoryLegacy.position)
        )
        route_for: dict[UUID, str] = {}
        for story_id, legacy_id in routes.all():
            route_for.setdefault(story_id, str(legacy_id))
        for story in stories:
            summaries[("story", story.id)] = {
                "title": story.title,
                "content_preview": story.content[:200] if story.content else "",
                "author_id": str(story.author_id),
                "visibility": story.visibility,
                "status": story.status,
                "favorite_count": story.favorite_count or 0,
                "legacy_id": route_for.get(story.id),
            }

    legacy_ids = ids_by_type.get("legacy")
    if legacy_ids:
        legacies = (
            (await db.execute(select(Legacy).where(Legacy.id.in_(legacy_ids))))
            .scalars()
            .all()
        )
        for legacy in legacies:
            summaries[("legacy", legacy.id)] = {
                "id": str(legacy.id),
                "name": legacy.name,
                "biography": legacy.biography,
                "visibility": legacy.visibility,
                "birth_date": str(legacy.birth_date) if legacy.birth_date else None,
                "death_date": str(legacy.death_date) if legacy.death_date else None,
                "favorite_count": legacy.favorite_count or 0,
            }

    media_ids = ids_by_type.get("media")
    if media_ids:
        medias = (
            (await db.execute(select(Media).where(Media.id.in_(media_ids))))
            .scalars()
            .all()
        )
        # Route through the first gallery the user may know (``legacy_known_to``),
        # as stories do above: an item readable through a public story may sit
        # in a private gallery the user is not a member of.
        gallery_routes = await db.execute(
            select(MediaLegacy.media_id, MediaLegacy.legacy_id)
            .join(Legacy, Legacy.id == MediaLegacy.legacy_id)
            .where(MediaLegacy.media_id.in_(media_ids), legacy_known_to(user_id))
            .order_by(MediaLegacy.media_id, MediaLegacy.position)
        )
        gallery_for: dict[UUID, str] = {}
        for media_id, legacy_id in gallery_routes.all():
            gallery_for.setdefault(media_id, str(legacy_id))
        for media in medias:
            allowed, _reason = await can_read_media(
                db, media, user_id, surface="favorites"
            )
            if not allowed:
                summaries[("media", media.id)] = _UNREADABLE
                continue
            summaries[("media", media.id)] = {
                "filename": media.filename,
                "content_type": media.content_type,
                "favorite_count": media.favorite_count or 0,
                "legacy_id": gallery_for.get(media.id),
            }

    return summaries
