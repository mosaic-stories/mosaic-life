"""API route for story rewrite (SSE streaming)."""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.middleware import require_auth
from app.database import get_db
from app.models.legacy import Legacy
from app.models.story import Story
from app.models.associations import StoryLegacy
from app.models.story_evolution import StoryEvolutionSession
from app.models.story_version import StoryVersion
from app.config import get_settings
from app.config.ai_rate_limits import (
    STORY_REWRITE_CONCURRENCY,
    STORY_REWRITE_THRESHOLDS,
)
from app.providers.registry import get_provider_registry
from app.schemas.ai import SSEErrorEvent
from app.schemas.rewrite import RewriteRequest
from app.schemas.story_evolution import EvolutionSSEChunkEvent, EvolutionSSEDoneEvent
from app.services.ai_concurrency import AIConcurrencyLimitError, AIConcurrencySlot
from app.services.ai_rate_limit import AIRateLimitError, enforce_ai_rate_limit
from app.services.ai_usage import usage_scope
from app.services.story_access import require_story_write_access
from app.services.story_writer import StoryWriterAgent

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/stories/{story_id}", tags=["rewrite"])


@router.post("/rewrite")
async def rewrite_story(
    story_id: UUID,
    data: RewriteRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    """Rewrite a story with AI assistance. Streams result via SSE.

    Gathers context from the conversation, graph database, and pinned items,
    then streams a full rewrite of the story content.
    """
    session_data = require_auth(request)
    user_id = session_data.user_id

    # Pre-stream checks must raise JSON HTTP errors (not SSE error streams).
    try:
        await enforce_ai_rate_limit(
            db, user_id, bucket="story_rewrite", thresholds=STORY_REWRITE_THRESHOLDS
        )
        slot = await AIConcurrencySlot.acquire(
            user_id, bucket="story_rewrite", limit=STORY_REWRITE_CONCURRENCY
        )
    except AIRateLimitError as e:
        raise HTTPException(
            status_code=429,
            detail=str(e),
            headers={"Retry-After": str(e.retry_after_seconds)},
        ) from e
    except AIConcurrencyLimitError as e:
        raise HTTPException(
            status_code=429,
            detail=str(e),
            headers={"Retry-After": str(e.retry_after_seconds)},
        ) from e
    # load_legacy_associations=False: this handler queries StoryLegacy
    # directly below for the primary legacy, so the gate's eager-load
    # would be an unused extra query.
    story = await require_story_write_access(
        db=db,
        story_id=story_id,
        user_id=user_id,
        action="rewrite",
        load_legacy_associations=False,
    )

    # Validate conversation ownership before loading summary (do not leak details)
    conversation_summary = ""
    if data.conversation_id:
        summary = await _get_conversation_summary(
            db=db,
            conversation_id=data.conversation_id,
            user_id=user_id,
        )
        if summary is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        conversation_summary = summary

    # Load legacy name
    legacy_name = "the person"
    legacy_result = await db.execute(
        select(StoryLegacy).where(
            StoryLegacy.story_id == story_id,
            StoryLegacy.role == "primary",
        )
    )
    primary = legacy_result.scalar_one_or_none()
    if primary:
        leg = await db.execute(select(Legacy).where(Legacy.id == primary.legacy_id))
        legacy = leg.scalar_one_or_none()
        if legacy:
            legacy_name = legacy.name

    writer = StoryWriterAgent()
    registry = get_provider_registry()
    llm = registry.get_llm_provider()

    from app.config.personas import get_persona

    persona = get_persona(data.persona_id)
    model_id = persona.model_id if persona else get_settings().default_chat_model_id

    async def rewrite_stream() -> AsyncGenerator[str, None]:
        try:
            # Build context from graph if available
            additional_context = ""
            try:
                graph_context_service = registry.get_graph_context_service()
                if graph_context_service and primary:
                    assembled = await graph_context_service.assemble_context(
                        query=data.content[:500],
                        legacy_id=primary.legacy_id,
                        user_id=user_id,
                        persona_type=data.persona_id,
                        db=db,
                        token_budget=2000,
                        legacy_name=legacy_name,
                    )
                    if assembled.formatted_context:
                        additional_context = (
                            "\n\n## Related Context\n" + assembled.formatted_context
                        )
            except Exception as exc:
                logger.warning(
                    "rewrite.graph_context_failed",
                    extra={"error": str(exc)},
                )

            # Build pinned facts context from context panel
            pinned_facts_context = ""
            if data.context_summary:
                pinned_facts_context += (
                    f"\n\n## Story Context Summary\n{data.context_summary}"
                )
            if data.pinned_facts:
                facts_text = "\n".join(
                    f"- [{f.category}] {f.content}"
                    + (f" — {f.detail}" if f.detail else "")
                    for f in data.pinned_facts
                )
                pinned_facts_context += (
                    f"\n\n## Key Details (user-curated)\n{facts_text}"
                )

            # Best-effort relationship context
            relationship_context = ""
            try:
                from app.services import member_profile as member_profile_service
                from app.services.relationship_context import (
                    format_relationship_context,
                )

                if primary:
                    profile = await member_profile_service.get_profile(
                        db, primary.legacy_id, user_id
                    )
                    relationship_context = format_relationship_context(
                        profile, legacy_name
                    )
            except Exception as exc:
                logger.warning(
                    "rewrite.relationship_context_failed",
                    extra={"error": str(exc)},
                )

            system_prompt = writer.build_system_prompt(
                writing_style=data.writing_style or "vivid",
                length_preference=data.length_preference or "similar",
                legacy_name=legacy_name,
                relationship_context=relationship_context,
                is_revision=False,
            )

            user_message = writer.build_user_message(
                original_story=data.content,
                summary_text=conversation_summary
                + additional_context
                + pinned_facts_context,
            )

            full_text = ""
            # The scope opens here, where the stream is consumed: the route
            # handler returns before Starlette iterates this generator.
            async with usage_scope(
                user_id,
                primary.legacy_id if primary else None,
                "story.rewrite",
                model=model_id,
            ):
                async for chunk in writer.stream_draft(
                    llm_provider=llm,
                    system_prompt=system_prompt,
                    user_message=user_message,
                    model_id=model_id,
                ):
                    full_text += chunk
                    event = EvolutionSSEChunkEvent(text=chunk)
                    yield f"data: {event.model_dump_json()}\n\n"

            # Save as draft version
            version = await _save_rewrite_version(
                db=db,
                story=story,
                content=full_text,
                user_id=user_id,
                conversation_id=data.conversation_id,
            )

            done_event = EvolutionSSEDoneEvent(
                version_id=version.id,
                version_number=version.version_number,
            )
            yield f"data: {done_event.model_dump_json()}\n\n"

        except Exception:
            logger.exception("rewrite.stream.error")
            await db.rollback()
            error_event = SSEErrorEvent(
                message="Rewrite failed. Please try again.",
                retryable=True,
            )
            yield f"data: {error_event.model_dump_json()}\n\n"
        finally:
            await slot.release()

    return StreamingResponse(
        rewrite_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


async def _get_conversation_summary(
    db: AsyncSession,
    conversation_id: str,
    user_id: UUID,
) -> str | None:
    """Load recent messages from a conversation as summary context."""
    from app.models.ai import AIConversation, AIMessage

    try:
        conversation_uuid = UUID(conversation_id)
    except ValueError:
        return None

    conv_result = await db.execute(
        select(AIConversation).where(
            AIConversation.id == conversation_uuid,
            AIConversation.user_id == user_id,
        )
    )
    conv = conv_result.scalar_one_or_none()
    if not conv:
        return None

    msg_result = await db.execute(
        select(AIMessage)
        .where(AIMessage.conversation_id == conversation_id)
        .order_by(AIMessage.created_at.desc())
        .limit(20)
    )
    messages = list(reversed(msg_result.scalars().all()))

    if not messages:
        return ""

    parts: list[str] = []
    for msg in messages:
        role = "User" if msg.role == "user" else "AI"
        parts.append(f"{role}: {msg.content}")

    return "\n".join(parts)


async def _save_rewrite_version(
    db: AsyncSession,
    story: Story,
    content: str,
    user_id: UUID,
    conversation_id: str | None,
) -> StoryVersion:
    """Save the rewritten content as a draft version.

    Replaces any existing draft for the story (enforced by the
    ``uq_story_versions_one_draft`` unique partial index) and links
    the new draft to the active evolution session when one exists.
    """
    # Find the active evolution session (if any) so we can link the draft
    evo_result = await db.execute(
        select(StoryEvolutionSession).where(
            StoryEvolutionSession.story_id == story.id,
            StoryEvolutionSession.phase.notin_(StoryEvolutionSession.TERMINAL_PHASES),
        )
    )
    evo_session = evo_result.scalar_one_or_none()

    # Delete any existing draft to satisfy the one-draft-per-story constraint
    existing_drafts = await db.execute(
        select(StoryVersion).where(
            StoryVersion.story_id == story.id,
            StoryVersion.status == "draft",
        )
    )
    for old_draft in existing_drafts.scalars():
        await db.delete(old_draft)
    await db.flush()

    # Get next version number
    max_result = await db.execute(
        select(StoryVersion.version_number)
        .where(StoryVersion.story_id == story.id)
        .order_by(StoryVersion.version_number.desc())
        .limit(1)
    )
    max_version = max_result.scalar_one_or_none() or 0

    draft = StoryVersion(
        story_id=story.id,
        version_number=max_version + 1,
        title=story.title,
        content=content,
        status="draft",
        source="ai_rewrite",
        created_by=user_id,
    )
    if conversation_id:
        draft.source_conversation_id = conversation_id  # type: ignore[assignment]

    db.add(draft)
    await db.flush()

    # Link draft to the evolution session so save-draft and accept work
    if evo_session:
        evo_session.draft_version_id = draft.id

    await db.commit()
    await db.refresh(draft)

    return draft
