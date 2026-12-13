"""Experimental World API read of derived text (``page-to-story`` Contract).

One operation, ``listDerivedTexts``, under
``/api/world/v1/legacies/{legacy_id}``. Access is ``media_access``'s media read
rule; nothing here decides access on its own. A read only: it notes no World
change.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends
from opentelemetry import trace
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..schemas.derived_text import WorldDerivedText
from ..services import derived_text as derived_text_service
from ..services.knowledge_read import KnowledgeAccess
from .no_store import private_no_store
from .world_deps import WORLD_ACCESS_RESPONSES, world_access

router = APIRouter(
    prefix="/api/world/v1/legacies/{legacy_id}",
    tags=["world-captures", "experimental"],
    responses=WORLD_ACCESS_RESPONSES,
)

tracer = trace.get_tracer("core-api.world")

_EXPERIMENTAL = {"x-experimental": True}


@router.get(
    "/media/{media_id}/derived-texts",
    operation_id="listDerivedTexts",
    response_model=list[WorldDerivedText],
    dependencies=[Depends(private_no_store)],
    summary="List a media item's derived text (experimental)",
    description=(
        "**Experimental.** Every text a machine made from one media item (a "
        "page's `transcription`, an audio `transcript`, a photo's "
        "`description`), oldest first, with its language, timed segments when "
        "it has them, model, requester and time. An item with none answers an "
        "empty list. Readable exactly when the item is: 404 for an item the "
        "caller may not read (such as a page attached only to another member's "
        "draft), for one outside this legacy, and for one that does not exist, "
        "all alike. The response is `Cache-Control: private, no-store`."
    ),
    responses={404: {"description": "No such media in this legacy, or not readable"}},
    openapi_extra=_EXPERIMENTAL,
)
async def list_derived_texts(
    media_id: UUID,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> list[WorldDerivedText]:
    with tracer.start_as_current_span("world.derived_texts.list") as span:
        span.set_attribute("legacy_id", str(access.legacy_id))
        span.set_attribute("media_id", str(media_id))
        result = await derived_text_service.list_derived_texts(db, access, media_id)
        span.set_attribute("count", len(result))
        return result
