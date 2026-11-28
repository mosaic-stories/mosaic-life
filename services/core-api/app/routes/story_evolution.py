"""API routes for story evolution sessions."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.middleware import require_auth
from app.database import get_db
from app.providers.registry import get_provider_registry
from app.schemas.story_evolution import (
    AcceptEvolutionRequest,
    DiscardSessionResponse,
    EvolutionSessionCreate,
    EvolutionSessionResponse,
    SaveDraftRequest,
)
from app.schemas.story_version import StoryVersionDetail
from app.services import activity as activity_service
from app.services import story_evolution as evolution_service


router = APIRouter(prefix="/api/stories/{story_id}/evolution", tags=["evolution"])


@router.post("", status_code=201, response_model=EvolutionSessionResponse)
async def start_evolution(
    story_id: UUID,
    data: EvolutionSessionCreate,
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
) -> EvolutionSessionResponse:
    """Start a new evolution session for a story."""
    session_data = require_auth(request)
    evo_session = await evolution_service.start_session(
        db=db,
        story_id=story_id,
        user_id=session_data.user_id,
        persona_id=data.persona_id,
        background_tasks=background_tasks,
        trigger=data.trigger,
    )

    registry = get_provider_registry()
    await evolution_service.generate_opening_message(
        db=db,
        session=evo_session,
        llm_provider=registry.get_llm_provider(),
        memory=registry.get_agent_memory(),
        graph_context_service=registry.get_graph_context_service(),
    )

    await activity_service.record_activity(
        db=db,
        user_id=session_data.user_id,
        action="ai_story_evolved",
        entity_type="story",
        entity_id=story_id,
        metadata={"persona_id": data.persona_id},
    )
    return EvolutionSessionResponse.model_validate(evo_session)


@router.get("/active", response_model=EvolutionSessionResponse)
async def get_active_session(
    story_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> EvolutionSessionResponse:
    """Get the active evolution session for a story."""
    session_data = require_auth(request)
    evo_session = await evolution_service.get_active_session(
        db=db,
        story_id=story_id,
        user_id=session_data.user_id,
    )
    if not evo_session:
        raise HTTPException(status_code=404, detail="No active evolution session")
    return EvolutionSessionResponse.model_validate(evo_session)


@router.post(
    "/discard-active",
    response_model=DiscardSessionResponse | None,
    status_code=200,
)
async def discard_active_session(
    story_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> DiscardSessionResponse | None:
    """Discard the active evolution session for a story."""
    session_data = require_auth(request)
    result = await evolution_service.discard_active_session(
        db=db,
        story_id=story_id,
        user_id=session_data.user_id,
    )
    if result is None:
        return None
    response = DiscardSessionResponse.model_validate(result.session)
    response.story_deleted = result.story_deleted
    return response


@router.post(
    "/save-draft",
    response_model=StoryVersionDetail,
)
async def save_manual_draft(
    story_id: UUID,
    data: SaveDraftRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> StoryVersionDetail:
    """Save the current editor content as a draft version."""
    session_data = require_auth(request)

    evo_session = await evolution_service.get_active_session(
        db=db,
        story_id=story_id,
        user_id=session_data.user_id,
    )
    if not evo_session:
        raise HTTPException(status_code=404, detail="No active evolution session")

    draft = await evolution_service.save_draft(
        db=db,
        session=evo_session,
        title=data.title,
        content=data.content,
        user_id=session_data.user_id,
        source="manual_edit",
    )

    return StoryVersionDetail.model_validate(draft)


@router.post(
    "/{session_id}/accept",
    response_model=EvolutionSessionResponse,
)
async def accept_session(
    story_id: UUID,
    session_id: UUID,
    request: Request,
    background_tasks: BackgroundTasks,
    data: AcceptEvolutionRequest | None = None,
    db: AsyncSession = Depends(get_db),
) -> EvolutionSessionResponse:
    """Accept the draft and complete the evolution session."""
    session_data = require_auth(request)
    evo_session = await evolution_service.accept_session(
        db=db,
        session_id=session_id,
        story_id=story_id,
        user_id=session_data.user_id,
        background_tasks=background_tasks,
        visibility=data.visibility if data is not None else None,
    )
    return EvolutionSessionResponse.model_validate(evo_session)
