"""Experimental World API people read: who a caller may name in one legacy.

``GET /api/world/v1/legacies/{legacy_id}/people`` (``listPeople``,
``story-told-by`` design D7; ``story-tellers`` spec). The list is
``teller.visible_people``; this route only narrows it by role. The read writes
nothing and notes no change.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from opentelemetry import trace
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..schemas.world import WorldPeople, WorldVisiblePerson
from ..services.knowledge_read import KnowledgeAccess
from ..services.legacy import ROLE_LEVELS
from ..services.teller import visible_people
from .world_deps import WORLD_ACCESS_RESPONSES, world_access

router = APIRouter(
    prefix="/api/world/v1/legacies/{legacy_id}",
    tags=["world-people", "experimental"],
    responses=WORLD_ACCESS_RESPONSES,
)

tracer = trace.get_tracer("core-api.world-people")

_EXPERIMENTAL = {"x-experimental": True}


@router.get(
    "/people",
    operation_id="listPeople",
    response_model=WorldPeople,
    summary="List the people a caller may name in a legacy (experimental)",
    description=(
        "**Experimental.** The people the caller can see in one legacy, for "
        "choosing who told a story: the legacy's subject, its non-pending "
        "members, and people without accounts who tell a story the caller can "
        "read there, are tagged in a photo of the legacy the caller can see, or "
        "were added by the caller. Each entry says which it is (`kind`). Sorted "
        "by name (case-insensitive), then identifier. Only members who may add "
        "stories (`advocate` and above) receive entries; other members receive "
        "an empty list. Members only. Read-only: it notes no change. Carries "
        "`Cache-Control: private, no-cache`."
    ),
    openapi_extra=_EXPERIMENTAL,
)
async def list_people(
    response: Response,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> WorldPeople:
    response.headers["Cache-Control"] = "private, no-cache"
    with tracer.start_as_current_span("world.people.read") as span:
        span.set_attribute("legacy_id", str(access.legacy_id))
        people: list[WorldVisiblePerson] = []
        if ROLE_LEVELS.get(access.role, 0) >= ROLE_LEVELS["advocate"]:
            people = [
                WorldVisiblePerson(
                    kind=person.kind,
                    person_id=person.person_id,
                    user_id=person.user_id,
                    name=person.name,
                )
                for person in await visible_people(db, access.user_id, access.legacy_id)
            ]
        span.set_attribute("count", len(people))
        return WorldPeople(people=people)
