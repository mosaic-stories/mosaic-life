"""Experimental World API routes: a legacy's gathered knowledge.

Namespace ``/api/world/v1/legacies/{legacy_id}`` with session-cookie auth
(proposal Q4). The contract may change until the World API change lands, and
every operation is tagged ``experimental``.

The review POSTs (``/claims/{claim_id}/confirm|dispute|withdraw``) use
``require_knowledge_access`` and ``get_visible_claim`` from
``app.services.knowledge_read`` so a claim the caller cannot see answers
exactly like one that does not exist (``CLAIM_NOT_FOUND``).
"""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth.middleware import require_auth
from ..database import get_db
from ..schemas.knowledge import (
    ClaimResponse,
    ClaimStatus,
    NodeListResponse,
    NodeResponse,
    NodeType,
)
from ..services import knowledge as knowledge_service
from ..services import knowledge_read as knowledge_read_service

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/world/v1/legacies/{legacy_id}",
    tags=["world-knowledge", "experimental"],
)

_EXPERIMENTAL = {"x-experimental": True}

NODE_NOT_FOUND = "Node not found"
CLAIM_NOT_FOUND = "Claim not found"
REVIEW_FORBIDDEN = "Your role does not allow reviewing details"


@router.get(
    "/nodes",
    response_model=NodeListResponse,
    summary="List the details gathered about a legacy (experimental)",
    description=(
        "**Experimental.** People, places, events and objects gathered from the "
        "legacy's stories, each with its claims, provenance and the evidence "
        "stories the caller can read. Members only; members below `advocate` "
        "receive confirmed claims only. Disputed claims are omitted unless "
        "`status=disputed` is requested. Cursor-paginated, ordered by name."
    ),
    openapi_extra=_EXPERIMENTAL,
)
async def list_nodes(
    legacy_id: UUID,
    request: Request,
    type: NodeType | None = Query(None, description="Only entities of this kind"),
    status: ClaimStatus | None = Query(
        None,
        description="Only claims with this status (default: proposed and confirmed)",
    ),
    cursor: str | None = Query(
        None, description="`next_cursor` from the previous page"
    ),
    limit: int = Query(
        knowledge_read_service.DEFAULT_PAGE_SIZE,
        ge=1,
        le=knowledge_read_service.MAX_PAGE_SIZE,
    ),
    db: AsyncSession = Depends(get_db),
) -> NodeListResponse:
    session = require_auth(request)
    access = await knowledge_read_service.require_knowledge_access(
        db, legacy_id=legacy_id, user_id=session.user_id
    )
    try:
        return await knowledge_read_service.list_nodes(
            db, access, node_type=type, status=status, cursor=cursor, limit=limit
        )
    except knowledge_read_service.InvalidCursor:
        raise HTTPException(status_code=422, detail="Invalid cursor") from None


@router.get(
    "/nodes/{node_id}",
    response_model=NodeResponse,
    summary="Get one gathered detail (experimental)",
    description=(
        "**Experimental.** One entity in the same shape as the list items. "
        "An entity the caller cannot see answers exactly like one that does not "
        "exist (404). Reviewers receive claims of every status unless `status` "
        "narrows it."
    ),
    openapi_extra=_EXPERIMENTAL,
)
async def get_node(
    legacy_id: UUID,
    node_id: UUID,
    request: Request,
    status: ClaimStatus | None = Query(
        None, description="Only claims with this status"
    ),
    db: AsyncSession = Depends(get_db),
) -> NodeResponse:
    session = require_auth(request)
    access = await knowledge_read_service.require_knowledge_access(
        db, legacy_id=legacy_id, user_id=session.user_id
    )
    node = await knowledge_read_service.get_node(db, access, node_id, status=status)
    if node is None:
        raise HTTPException(status_code=404, detail=NODE_NOT_FOUND)
    return node


async def _review(
    db: AsyncSession,
    request: Request,
    *,
    legacy_id: UUID,
    claim_id: UUID,
    vote: str,
) -> ClaimResponse:
    """Apply a review mark and return the claim as the reviewer now sees it.

    Order matters so that a caller learns nothing they should not: membership
    first (403, as on the read routes), then the reviewer role (403 for every
    claim id, so an ``admirer`` cannot probe for existence), then visibility
    (404, identical for a missing claim, one in another legacy and one the
    caller has no readable evidence for) before any mark is stored.
    """
    session = require_auth(request)
    access = await knowledge_read_service.require_knowledge_access(
        db, legacy_id=legacy_id, user_id=session.user_id
    )
    if not access.can_review:
        raise HTTPException(status_code=403, detail=REVIEW_FORBIDDEN)
    if await knowledge_read_service.get_visible_claim(db, access, claim_id) is None:
        raise HTTPException(status_code=404, detail=CLAIM_NOT_FOUND)

    try:
        await knowledge_service.set_claim_vote(
            db, claim_id=claim_id, user_id=session.user_id, vote=vote
        )
    except knowledge_service.ClaimNotFound:
        raise HTTPException(status_code=404, detail=CLAIM_NOT_FOUND) from None

    # Re-read after the commit: status and confirmed_by reflect the new mark,
    # and a claim just disputed is still returned to the reviewer (reviewers
    # see every status here).
    claim = await knowledge_read_service.get_visible_claim(db, access, claim_id)
    if claim is None:
        raise HTTPException(status_code=404, detail=CLAIM_NOT_FOUND)
    return claim


_REVIEW_RESPONSES: dict[int | str, dict[str, str]] = {
    403: {"description": "Not a member, or a role that cannot review"},
    404: {"description": "No such claim, or one the caller cannot see"},
}


@router.post(
    "/claims/{claim_id}/confirm",
    response_model=ClaimResponse,
    responses=_REVIEW_RESPONSES,
    summary="Mark a gathered detail as right (experimental)",
    description=(
        "**Experimental.** Stores the caller's `confirm` mark (replacing any earlier "
        "mark of theirs) and returns the claim. Requires role `advocate` or above. "
        "Idempotent."
    ),
    openapi_extra=_EXPERIMENTAL,
)
async def confirm_claim(
    legacy_id: UUID,
    claim_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> ClaimResponse:
    return await _review(
        db,
        request,
        legacy_id=legacy_id,
        claim_id=claim_id,
        vote=knowledge_service.VOTE_CONFIRM,
    )


@router.post(
    "/claims/{claim_id}/dispute",
    response_model=ClaimResponse,
    responses=_REVIEW_RESPONSES,
    summary="Mark a gathered detail as not right (experimental)",
    description=(
        "**Experimental.** Stores the caller's `dispute` mark (replacing any earlier "
        "mark of theirs) and returns the claim, now with status `disputed`. "
        "Requires role `advocate` or above. Idempotent."
    ),
    openapi_extra=_EXPERIMENTAL,
)
async def dispute_claim(
    legacy_id: UUID,
    claim_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> ClaimResponse:
    return await _review(
        db,
        request,
        legacy_id=legacy_id,
        claim_id=claim_id,
        vote=knowledge_service.VOTE_DISPUTE,
    )


@router.post(
    "/claims/{claim_id}/withdraw",
    response_model=ClaimResponse,
    responses=_REVIEW_RESPONSES,
    summary="Withdraw the caller's mark from a detail (experimental)",
    description=(
        "**Experimental.** Removes the caller's mark, if any, and returns the "
        "claim with its status recalculated. Requires role `advocate` or above. "
        "Idempotent: withdrawing when there is no mark succeeds unchanged."
    ),
    openapi_extra=_EXPERIMENTAL,
)
async def withdraw_claim(
    legacy_id: UUID,
    claim_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> ClaimResponse:
    return await _review(
        db,
        request,
        legacy_id=legacy_id,
        claim_id=claim_id,
        vote=knowledge_service.VOTE_WITHDRAW,
    )
