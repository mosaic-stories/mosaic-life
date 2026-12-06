"""Activity tracking API routes."""

import secrets
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth.middleware import require_auth
from ..config.settings import get_settings
from ..database import get_db
from ..schemas.activity import (
    ActivityFeedResponse,
    ActivityItem,
    CleanupResponse,
    EnrichedRecentItemsResponse,
    RecentItemsResponse,
    SocialFeedResponse,
)
from ..services import activity as activity_service
from .no_store import private_no_store

router = APIRouter(prefix="/api/activity", tags=["activity"])

EntityTypeParam = Literal["legacy", "story", "media", "conversation"]


@router.get("", response_model=ActivityFeedResponse)
async def get_activity_feed(
    request: Request,
    entity_type: EntityTypeParam | None = Query(
        None, description="Filter by entity type"
    ),
    action: str | None = Query(None, description="Filter by action"),
    cursor: str | None = Query(None, description="ISO timestamp cursor for pagination"),
    limit: int = Query(20, ge=1, le=100, description="Max items to return"),
    db: AsyncSession = Depends(get_db),
) -> ActivityFeedResponse:
    """Get the current user's activity feed."""
    session = require_auth(request)

    cursor_dt = None
    if cursor:
        cursor_dt = datetime.fromisoformat(cursor)

    result = await activity_service.get_activity_feed(
        db=db,
        user_id=session.user_id,
        entity_type=entity_type,
        action=action,
        cursor=cursor_dt,
        limit=limit,
    )
    # Convert ORM objects to ActivityItem, mapping metadata_ -> metadata.
    # This is the requesting user's own feed, so the actor is always "You";
    # `get_activity_feed` already restricts rows to templated (action,
    # entity_type) pairs, so `summary` is guaranteed non-None here.
    items = []
    for item in result["items"]:
        summary = activity_service.render_activity_sentence(
            action=item.action,
            entity_type=item.entity_type,
            actor_name="You",
            metadata=item.metadata_,
        )
        if summary is None:
            continue
        items.append(
            ActivityItem(
                id=item.id,
                action=item.action,
                entity_type=item.entity_type,
                entity_id=item.entity_id,
                metadata=item.metadata_,
                created_at=item.created_at,
                summary=summary,
            )
        )
    return ActivityFeedResponse(
        items=items,
        next_cursor=result["next_cursor"],
        has_more=result["has_more"],
        tracking_enabled=result["tracking_enabled"],
    )


@router.get("/recent", response_model=RecentItemsResponse)
async def get_recent_items(
    request: Request,
    entity_type: EntityTypeParam | None = Query(
        None, description="Filter by entity type"
    ),
    limit: int = Query(10, ge=1, le=50, description="Max items to return"),
    db: AsyncSession = Depends(get_db),
) -> RecentItemsResponse:
    """Get the current user's recently interacted-with items (deduplicated)."""
    session = require_auth(request)

    result = await activity_service.get_recent_items(
        db=db,
        user_id=session.user_id,
        entity_type=entity_type,
        limit=limit,
    )
    return RecentItemsResponse(**result)


@router.get(
    "/feed", response_model=SocialFeedResponse, dependencies=[Depends(private_no_store)]
)
async def get_social_feed(
    request: Request,
    cursor: str | None = Query(None, description="ISO timestamp cursor for pagination"),
    limit: int = Query(5, ge=1, le=20, description="Max items to return"),
    db: AsyncSession = Depends(get_db),
) -> SocialFeedResponse:
    """Get the social activity feed — own + co-member actions on shared legacies."""
    session = require_auth(request)

    cursor_dt = None
    if cursor:
        cursor_dt = datetime.fromisoformat(cursor)

    result = await activity_service.get_social_feed(
        db=db,
        user_id=session.user_id,
        cursor=cursor_dt,
        limit=limit,
    )
    return SocialFeedResponse(**result)


@router.get(
    "/recent/enriched",
    response_model=EnrichedRecentItemsResponse,
    dependencies=[Depends(private_no_store)],
)
async def get_enriched_recent_items(
    request: Request,
    entity_type: EntityTypeParam | None = Query(
        None, description="Filter by entity type"
    ),
    action: str | None = Query(None, description="Filter by action type"),
    limit: int = Query(10, ge=1, le=50, description="Max items to return"),
    db: AsyncSession = Depends(get_db),
) -> EnrichedRecentItemsResponse:
    """Get recent items with entity enrichment and optional action filter."""
    session = require_auth(request)

    result = await activity_service.get_enriched_recent_items(
        db=db,
        user_id=session.user_id,
        action=action,
        entity_type=entity_type,
        limit=limit,
    )
    return EnrichedRecentItemsResponse(**result)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def clear_activity(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> None:
    """Clear all activity history for the current user."""
    session = require_auth(request)
    await activity_service.clear_user_activity(db=db, user_id=session.user_id)
    await db.commit()


# Internal cleanup endpoint — called by Kubernetes CronJob
internal_router = APIRouter(prefix="/api/internal/activity", tags=["activity-internal"])


async def _verify_internal_token(
    authorization: str | None = Header(None),
) -> None:
    """Verify the internal API token for CronJob endpoints.

    Protected by a bearer token configured via INTERNAL_API_TOKEN env var.
    In dev (when no token is configured), the endpoint is open.
    """
    settings = get_settings()
    expected = settings.internal_api_token
    if not expected:
        # No token configured (local dev) — allow open access
        return
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing internal API token")
    provided = authorization.removeprefix("Bearer ").strip()
    if not secrets.compare_digest(provided, expected):
        raise HTTPException(status_code=403, detail="Invalid internal API token")


@internal_router.get(
    "/cleanup",
    response_model=CleanupResponse,
    dependencies=[Depends(_verify_internal_token)],
)
async def run_cleanup(
    db: AsyncSession = Depends(get_db),
) -> CleanupResponse:
    """Run tiered retention cleanup. Called by CronJob."""
    deleted = await activity_service.run_retention_cleanup(db=db)
    await db.commit()
    return CleanupResponse(deleted_count=deleted)
