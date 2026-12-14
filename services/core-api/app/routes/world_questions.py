"""Experimental World API questions read: open questions for one legacy.

``GET /api/world/v1/legacies/{legacy_id}/questions``. See the ``world-questions``
spec of the ``question-engine`` change. The read writes nothing, notes no change
and calls no model.
"""

from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from opentelemetry import trace
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..observability.metrics import WORLD_QUESTION_RESPONSES
from ..schemas.world import (
    WorldQuestionConversation,
    WorldQuestionResponseRecord,
    WorldQuestionResponseWrite,
    WorldQuestions,
)
from ..services.knowledge_read import KnowledgeAccess
from ..services.questions.read import find_open_question, read_questions
from ..services.questions.respond import (
    create_question_conversation,
    is_own_story_in_legacy,
    story_tells_photo_question,
)
from ..services.questions.responses import upsert_response
from ..services.world_snapshot import etag_for, etag_matches
from .world_deps import WORLD_ACCESS_RESPONSES, world_access

router = APIRouter(
    prefix="/api/world/v1/legacies/{legacy_id}",
    tags=["world-questions", "experimental"],
    responses=WORLD_ACCESS_RESPONSES,
)

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.world")

CONTRIBUTE_FORBIDDEN = "Your role does not allow answering questions"
QUESTION_NOT_FOUND = "Question not found"
STORY_NOT_YOURS = "The story must be your own story in this legacy"

_EXPERIMENTAL = {"x-experimental": True}
_ETAG_HEADER = {
    "ETag": {
        "description": "Weak tag of the caller's view, responses and the date. Send "
        "it back as `If-None-Match`.",
        "schema": {"type": "string"},
    }
}


@router.get(
    "/questions",
    operation_id="listQuestions",
    response_model=WorldQuestions,
    summary="Read a legacy's open questions (experimental)",
    description=(
        "**Experimental.** Open questions for the caller in one legacy, derived "
        "only from what the caller can see, so none names an entity the caller "
        "cannot. A question is a `gap` (a house-lens rule found it in the caller's "
        "view; it carries the rule, the entity when there is one, and a written "
        "reason) or a written `starter`. Gap questions come first, then starters in "
        "an order that changes daily per member. Each carries a stable `id` and the "
        "ways it can be answered. `lens` accepts `house`; without it the read "
        "returns house questions and every starter. At most `limit` questions "
        "(default 3, maximum 20) are returned and `has_more` says whether others "
        "exist, never how many. Questions the caller answered or put away are left "
        "out. Only `advocate` and above receive questions: other members get an "
        "empty list and `viewer.can_review` false. Members only. Read-only: no "
        "change is noted and no model is called. The response carries a weak "
        "`ETag` and `Cache-Control: private, no-cache`; `If-None-Match` with the "
        "current tag answers 304 with no body."
    ),
    responses={
        200: {"headers": _ETAG_HEADER},
        304: {
            "description": "Nothing changed since `If-None-Match`; no body.",
            "headers": _ETAG_HEADER,
        },
    },
    openapi_extra=_EXPERIMENTAL,
)
async def list_questions(
    lens: Literal["house"] | None = Query(
        None,
        description="`house` returns only house questions. Without it, house "
        "questions and every starter.",
    ),
    limit: int = Query(3, ge=1, le=20, description="Most questions to return."),
    if_none_match: str | None = Header(
        None,
        alias="If-None-Match",
        description="The `ETag` of the answer the caller holds. A match answers 304.",
    ),
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> Response:
    result = await read_questions(db, access, lens=lens, limit=limit)
    headers = {"ETag": etag_for(result.digest), "Cache-Control": "private, no-cache"}
    if etag_matches(if_none_match, result.digest):
        return Response(status_code=304, headers=headers)
    return Response(
        content=result.body.model_dump_json(),
        media_type="application/json",
        headers=headers,
    )


_WRITE_RESPONSES: dict[int | str, dict[str, str]] = {
    403: {"description": "Not a member, or a role below `advocate`"},
    404: {"description": "The question is not among the caller's open questions"},
}


def _require_contributor(access: KnowledgeAccess) -> None:
    """403 for members below ``advocate``, before anything is looked up."""
    if not access.can_review:
        raise HTTPException(status_code=403, detail=CONTRIBUTE_FORBIDDEN)


@router.put(
    "/questions/{question_id}/response",
    operation_id="respondToQuestion",
    response_model=WorldQuestionResponseRecord,
    summary="Answer a question or put it away (experimental)",
    description=(
        "**Experimental.** Records the caller's reply to one of their open "
        "questions; the latest reply replaces an earlier one. `answered` (with the "
        "caller's own `story_id` in this legacy, if they wrote one) hides the "
        "question from the caller for good; `put_away` hides it for 30 days. Other "
        "members' questions and the legacy's knowledge are unchanged and no world "
        "change is recorded. Requires role `advocate` or above (403). 404 unless "
        "`question_id` is among the caller's open questions, or is the photo "
        "question of a photo already attached to the caller's own `story_id` (an "
        "attached photo closes its question), so replies cannot be planted for "
        "arbitrary keys. 422 unless `story_id`, when given, is the "
        "caller's own story in this legacy."
    ),
    responses={
        **_WRITE_RESPONSES,
        422: {"description": "The story is not the caller's own story in this legacy"},
    },
    openapi_extra=_EXPERIMENTAL,
)
async def respond_to_question(
    question_id: str,
    body: WorldQuestionResponseWrite,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> WorldQuestionResponseRecord:
    _require_contributor(access)
    with tracer.start_as_current_span("world.questions.respond") as span:
        span.set_attribute("legacy_id", str(access.legacy_id))
        span.set_attribute("response", body.response)
        if await find_open_question(db, access, question_id) is None and not (
            # A photo question closes when its photo is attached, which the
            # editor does before it records the answer.
            body.response == "answered"
            and body.story_id is not None
            and await is_own_story_in_legacy(
                db,
                user_id=access.user_id,
                legacy_id=access.legacy_id,
                story_id=body.story_id,
            )
            and await story_tells_photo_question(
                db,
                legacy_id=access.legacy_id,
                story_id=body.story_id,
                question_id=question_id,
            )
        ):
            raise HTTPException(status_code=404, detail=QUESTION_NOT_FOUND)
        if body.story_id is not None and not await is_own_story_in_legacy(
            db,
            user_id=access.user_id,
            legacy_id=access.legacy_id,
            story_id=body.story_id,
        ):
            raise HTTPException(status_code=422, detail=STORY_NOT_YOURS)
        row = await upsert_response(
            db,
            user_id=access.user_id,
            legacy_id=access.legacy_id,
            question_key=question_id,
            response=body.response,
            story_id=body.story_id,
        )
        record = WorldQuestionResponseRecord(
            question_id=question_id,
            response=body.response,
            story_id=row.story_id,
            conversation_id=row.conversation_id,
            updated_at=row.updated_at,
        )
        await db.commit()
    WORLD_QUESTION_RESPONSES.labels(response=body.response).inc()
    # Question text and entity names are never logged.
    logger.info(
        "world.questions.responded",
        extra={
            "legacy_id": str(access.legacy_id),
            "user_id": str(access.user_id),
            "question_key": question_id,
            "response": body.response,
        },
    )
    return record


@router.post(
    "/questions/{question_id}/conversation",
    operation_id="startQuestionConversation",
    response_model=WorldQuestionConversation,
    summary="Talk a question through with the biographer (experimental)",
    description=(
        "**Experimental.** Creates a biographer conversation linked to the legacy "
        "whose first message is the question, records the question as `answered` "
        "with that conversation, and returns `conversation_id`, all in one "
        "transaction. Open the AI chat on it with seed mode `question` and the "
        "biographer's opening streams through the existing seed path. Requires "
        "role `advocate` or above (403). 404 unless `question_id` is among the "
        "caller's open questions, and then no conversation is created."
    ),
    responses=_WRITE_RESPONSES,
    openapi_extra=_EXPERIMENTAL,
)
async def start_question_conversation(
    question_id: str,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> WorldQuestionConversation:
    _require_contributor(access)
    with tracer.start_as_current_span("world.questions.respond") as span:
        span.set_attribute("legacy_id", str(access.legacy_id))
        span.set_attribute("response", "answered")
        question = await find_open_question(db, access, question_id)
        if question is None:
            raise HTTPException(status_code=404, detail=QUESTION_NOT_FOUND)
        conversation = await create_question_conversation(
            db,
            user_id=access.user_id,
            legacy_id=access.legacy_id,
            text=question.text,
        )
        await upsert_response(
            db,
            user_id=access.user_id,
            legacy_id=access.legacy_id,
            question_key=question_id,
            response="answered",
            conversation_id=conversation.id,
        )
        conversation_id = conversation.id
        await db.commit()
    WORLD_QUESTION_RESPONSES.labels(response="answered").inc()
    logger.info(
        "world.questions.responded",
        extra={
            "legacy_id": str(access.legacy_id),
            "user_id": str(access.user_id),
            "question_key": question_id,
            "response": "answered",
        },
    )
    return WorldQuestionConversation(conversation_id=conversation_id)
