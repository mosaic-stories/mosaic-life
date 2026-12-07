"""Person API routes."""

import logging
from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth.middleware import require_auth
from ..database import get_db
from ..schemas.person import PersonMatchResponse, PersonRename, PersonSearchResult
from ..services.person import find_match_candidates
from ..services.person import rename_person as rename_person_svc
from ..services.person import search_persons as search_persons_svc

router = APIRouter(prefix="/api/persons", tags=["persons"])
logger = logging.getLogger(__name__)


@router.get(
    "/match-candidates",
    response_model=PersonMatchResponse,
    summary="Find potential Person matches",
)
async def get_match_candidates(
    request: Request,
    name: str = Query(..., min_length=1, max_length=200, description="Name to match"),
    birth_date: date | None = Query(None, description="Birth date for scoring"),
    death_date: date | None = Query(None, description="Death date for scoring"),
    db: AsyncSession = Depends(get_db),
) -> PersonMatchResponse:
    session = require_auth(request)

    # Person names are never logged (story-told-by design, Observability).
    logger.info(
        "person.match_candidates",
        extra={"user_id": str(session.user_id)},
    )

    candidates = await find_match_candidates(
        db=db,
        viewer_id=session.user_id,
        name=name,
        birth_date=birth_date,
        death_date=death_date,
    )

    return PersonMatchResponse(candidates=candidates)


@router.get(
    "/search",
    response_model=list[PersonSearchResult],
    summary="Search persons by name",
)
async def search_persons(
    request: Request,
    q: str = Query(..., min_length=1, max_length=200, description="Search query"),
    legacy_id: UUID = Query(..., description="Scope to persons linked to this legacy"),
    db: AsyncSession = Depends(get_db),
) -> list[PersonSearchResult]:
    """Search persons by name."""
    session = require_auth(request)
    logger.info(
        "person.search",
        extra={
            "user_id": str(session.user_id),
            "legacy_id": str(legacy_id),
        },
    )
    return await search_persons_svc(
        db=db,
        user_id=session.user_id,
        query=q,
        legacy_id=legacy_id,
    )


@router.patch(
    "/{person_id}",
    response_model=PersonSearchResult,
    summary="Rename a person you created",
)
async def rename_person(
    person_id: UUID,
    body: PersonRename,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> PersonSearchResult:
    """Correct the name of a person record the caller created.

    404 when unknown or not the caller's; 403 for a subject or a record linked
    to an account; 409 while another member's story or photo uses it.
    """
    session = require_auth(request)
    person = await rename_person_svc(
        db=db, user_id=session.user_id, person_id=person_id, name=body.name
    )
    return PersonSearchResult(id=person.id, canonical_name=person.canonical_name)
