"""Experimental World API snapshot: one legacy's world in a single response.

``GET /api/world/v1/legacies/{legacy_id}/world``. See the ``world-snapshot``
spec of the ``world-api-foundation`` change.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Header, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..schemas.world import WorldSnapshot
from ..services import world_snapshot as world_snapshot_service
from ..services.knowledge_read import KnowledgeAccess
from .world_deps import WORLD_ACCESS_RESPONSES, world_access

router = APIRouter(
    prefix="/api/world/v1/legacies/{legacy_id}",
    tags=["world-snapshot", "experimental"],
    responses=WORLD_ACCESS_RESPONSES,
)

_EXPERIMENTAL = {"x-experimental": True}
_ETAG_HEADER = {
    "ETag": {
        "description": "Weak tag of the caller's full view. Send it back as "
        "`If-None-Match`; it changes only when something the caller can see changes.",
        "schema": {"type": "string"},
    }
}


@router.get(
    "/world",
    operation_id="getWorld",
    response_model=WorldSnapshot,
    summary="Read a legacy's world (experimental)",
    description=(
        "**Experimental.** Everything the caller may see of one legacy in a single "
        "response: entities, claims (edges are claims whose object is an entity), "
        "story summaries and the users they refer to, plus the legacy header, the "
        "caller's role and a cursor. Items refer to each other by identifier and "
        "every reference resolves inside the response. Members only; members below "
        "`advocate` receive confirmed claims only. Disputed claims are left out "
        "unless `include=disputed` is passed by a reviewer. Not paged. The response "
        "carries a weak `ETag` (digest of the caller's view) and "
        "`Cache-Control: private, no-cache`; `If-None-Match` with the current tag "
        "answers 304 with no body, with or without `since`. With `since`, the "
        "response is a delta (`mode: delta`): the current form of each visible item "
        "the change log names after the cursor (plus what those items refer to), "
        "and `present`, the identifiers of everything visible now; drop any held "
        "item missing from `present`. The ETag on a delta is still the digest of "
        "the full view. A cursor that cannot be honored (unreadable, another user's "
        "or legacy's, older than the log, issued for a different `include`, or older "
        "than a change to the caller's own membership) is answered with "
        "`mode: full`, not an error."
    ),
    responses={
        200: {"headers": _ETAG_HEADER},
        304: {
            "description": "The caller's view still matches `If-None-Match`; no body.",
            "headers": _ETAG_HEADER,
        },
    },
    openapi_extra=_EXPERIMENTAL,
)
async def get_world(
    include: Literal["disputed"] | None = Query(
        None,
        description="`disputed` adds disputed claims. Honored for `advocate` and "
        "above; ignored for other members.",
    ),
    since: str | None = Query(
        None,
        max_length=1024,
        description="A `cursor` from an earlier response. Answers with the items that "
        "changed since (`mode: delta`) plus `present`, or with a full snapshot "
        "(`mode: full`) when the cursor cannot be honored.",
    ),
    if_none_match: str | None = Header(
        None,
        alias="If-None-Match",
        description="The `ETag` of the view the caller holds. A match answers 304 "
        "with no body, with or without `since`.",
    ),
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> Response:
    result = await world_snapshot_service.read_world(
        db,
        access,
        include_disputed=include == "disputed",
        since=since,
        if_none_match=if_none_match,
    )
    headers = {"ETag": result.etag, "Cache-Control": "private, no-cache"}
    if result.mode == "not_modified":
        return Response(status_code=304, headers=headers)
    return Response(content=result.body, media_type="application/json", headers=headers)
