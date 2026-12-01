"""Experimental World API waiting read: what waits for the caller in one legacy.

``GET /api/world/v1/legacies/{legacy_id}/waiting``. See the ``world-waiting``
spec of the ``overview-waiting-card`` change. The read writes nothing and notes
no change.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..schemas.world import WorldWaiting
from ..services import world_waiting as world_waiting_service
from ..services.knowledge_read import KnowledgeAccess
from .world_deps import WORLD_ACCESS_RESPONSES, world_access

router = APIRouter(
    prefix="/api/world/v1/legacies/{legacy_id}",
    tags=["world-waiting", "experimental"],
    responses=WORLD_ACCESS_RESPONSES,
)

_EXPERIMENTAL = {"x-experimental": True}


@router.get(
    "/waiting",
    operation_id="getWaiting",
    response_model=WorldWaiting,
    summary="Read what is waiting in a legacy (experimental)",
    description=(
        "**Experimental.** What waits for the caller in one legacy, without "
        "downloading its world. A detail is waiting when it is an entity other "
        "than the legacy's subject whose identity claim the caller can see and is "
        "still `proposed`: the details the legacy page labels as suggested. "
        "`details.count` is how many are waiting, `details.newest_at` is when the "
        "newest was gathered, and `details.sample` names up to three of them, most "
        "recently gathered first, then by name. Only reviewers are told anything: "
        "for other members `viewer.can_review` is false, the count is zero and the "
        "sample is empty. Members only. Read-only: it notes no change, so sync and "
        "event streams are unaffected. Carries `Cache-Control: private, no-cache`."
    ),
    openapi_extra=_EXPERIMENTAL,
)
async def get_waiting(
    response: Response,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> WorldWaiting:
    response.headers["Cache-Control"] = "private, no-cache"
    return await world_waiting_service.read_waiting(db, access)
