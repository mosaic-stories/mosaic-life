"""Service layer for story evolution session management."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING

from opentelemetry import trace
from prometheus_client import Counter

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai import AIConversation
from app.models.associations import ConversationLegacy, StoryLegacy
from app.models.story import Story
from app.models.story_evolution import StoryEvolutionSession
from app.models.story_version import StoryVersion
from app.services import capture_rules, story_audience
from app.services.ai_usage import usage_scope
from app.services.knowledge import remove_story_knowledge
from app.services.photos.inline import sync_inline_attachments
from app.services.story_access import require_story_write_access
from app.services.teller import notify_named_tellers, remove_unused_person
from app.services.story_version import (
    mint_version_at_boundary,
    promote_draft_at_boundary,
    story_legacy_ids,
)
from app.services.world_changes import note_story_fanout

if TYPE_CHECKING:
    from app.adapters.ai import LLMProvider, AgentMemory
    from app.services.graph_context import GraphContextService

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.story_evolution")

EVOLVE_SESSIONS_STARTED = Counter(
    "evolve_sessions_started_total",
    "Evolution sessions created, labeled by the trigger that created them",
    ["trigger"],
)


@dataclass
class DiscardSessionResult:
    """Result returned by discard operations.

    Wraps the discarded session and indicates whether the story was deleted
    (draft stories are deleted entirely on discard).
    """

    session: StoryEvolutionSession
    story_deleted: bool


async def _require_story_author(
    db: AsyncSession, story_id: uuid.UUID, user_id: uuid.UUID
) -> Story:
    """Load story and verify user is the author.

    Delegates to the canonical story-access write gate. Skips the
    read gate's `legacy_associations` eager-load: none of this module's
    callers touch it on the returned `Story`.
    """
    return await require_story_write_access(
        db=db,
        story_id=story_id,
        user_id=user_id,
        action="evolve",
        load_legacy_associations=False,
    )


async def _get_session(
    db: AsyncSession,
    session_id: uuid.UUID,
    story_id: uuid.UUID,
    user_id: uuid.UUID,
) -> StoryEvolutionSession:
    """Load session and verify ownership. Raises 404 or 403."""
    result = await db.execute(
        select(StoryEvolutionSession).where(
            StoryEvolutionSession.id == session_id,
            StoryEvolutionSession.story_id == story_id,
        )
    )
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="Evolution session not found")
    if session.created_by != user_id:
        raise HTTPException(status_code=403, detail="Not authorized")
    return session


async def start_session(
    db: AsyncSession,
    story_id: uuid.UUID,
    user_id: uuid.UUID,
    persona_id: str,
    background_tasks: BackgroundTasks,
    trigger: str | None = None,
) -> StoryEvolutionSession:
    """Start a new evolution session for a story.

    ``trigger`` records which first AI action (chat, context, rewrite,
    manual_save) caused the session to be lazily created, for observability.
    """
    with (
        tracer.start_as_current_span("story_evolution.start_session") as span,
        tracer.start_as_current_span("evolve.session.ensure") as ensure_span,
    ):
        span.set_attribute("story_id", str(story_id))
        span.set_attribute("user_id", str(user_id))
        span.set_attribute("persona_id", persona_id)
        ensure_span.set_attribute("trigger", trigger or "unknown")
        ensure_span.set_attribute("session_created", False)
        story = await _require_story_author(db, story_id, user_id)

        # Check for existing non-terminal session
        existing = await db.execute(
            select(StoryEvolutionSession).where(
                StoryEvolutionSession.story_id == story_id,
                StoryEvolutionSession.phase.notin_(
                    StoryEvolutionSession.TERMINAL_PHASES
                ),
            )
        )
        if existing.scalar_one_or_none():
            raise HTTPException(
                status_code=409,
                detail="An active evolution session already exists for this story",
            )

        # Get primary legacy for conversation
        legacy_result = await db.execute(
            select(StoryLegacy).where(
                StoryLegacy.story_id == story_id,
                StoryLegacy.role == "primary",
            )
        )
        primary_legacy = legacy_result.scalar_one_or_none()
        if not primary_legacy:
            raise HTTPException(
                status_code=422, detail="Story must have a primary legacy"
            )

        # Entering Evolve is itself a boundary (design.md Decision 3): if the
        # previous editing session left uncaptured edits, mint a version for
        # them now so the pre-AI state is preserved before the workspace
        # opens on top of it. Must run before `base_version_number` is
        # derived below -- a mint here changes `story.active_version_id`.
        if story.pending_edit_since is not None:
            await mint_version_at_boundary(
                db,
                story,
                reason="evolve_entry",
                user_id=user_id,
                background_tasks=background_tasks,
            )

        # Determine base version number (re-derived after the possible mint
        # above, so it reflects whichever version is now active).
        base_version_number = 1
        if story.active_version_id:
            version_result = await db.execute(
                select(StoryVersion.version_number).where(
                    StoryVersion.id == story.active_version_id
                )
            )
            vn = version_result.scalar_one_or_none()
            if vn:
                base_version_number = vn

        # Create conversation for elicitation
        conversation = AIConversation(
            user_id=user_id,
            persona_id=persona_id,
            title=f"Story Evolution: {story.title}",
        )
        db.add(conversation)
        await db.flush()

        # Link conversation to legacy
        conv_legacy = ConversationLegacy(
            conversation_id=conversation.id,
            legacy_id=primary_legacy.legacy_id,
            role="primary",
            position=0,
        )
        db.add(conv_legacy)

        # Create session
        session = StoryEvolutionSession(
            story_id=story_id,
            base_version_number=base_version_number,
            conversation_id=conversation.id,
            phase="elicitation",
            created_by=user_id,
        )
        db.add(session)
        await db.commit()
        await db.refresh(session)

        # Only record "a session was created" telemetry once creation has
        # actually succeeded — recording it earlier would inflate the
        # counter/span on every 403/404/409/422 short-circuit above.
        ensure_span.set_attribute("session_created", True)
        EVOLVE_SESSIONS_STARTED.labels(trigger=trigger or "unknown").inc()

        logger.info(
            "evolution.session.started",
            extra={
                "session_id": str(session.id),
                "story_id": str(story_id),
                "user_id": str(user_id),
                "persona_id": persona_id,
                "trigger": trigger or "unknown",
            },
        )
        logger.info(
            "evolve.session.ensure",
            extra={"trigger": trigger or "unknown", "session_created": True},
        )

        return session


_OPENING_INSTRUCTION = (
    "[System] The user has just started a story evolution session. "
    "This is the very first message in the conversation. Please:\n"
    "1. Briefly greet the user and introduce what you'll be doing together\n"
    "2. Share what stood out to you about the story — key moments, themes, "
    "or details that caught your attention\n"
    "3. Suggest 2-3 specific directions they could explore to deepen the story "
    "(use the story context provided, including any connected stories or people)\n"
    "4. Let them know they're free to take the conversation in any direction\n\n"
    "Keep it warm, concise, and inviting. Use 2-3 short paragraphs."
)


async def generate_opening_message(
    db: AsyncSession,
    session: StoryEvolutionSession,
    llm_provider: LLMProvider,
    memory: AgentMemory,
    graph_context_service: GraphContextService | None = None,
) -> None:
    """Generate an opening message from the persona for a new evolution session.

    Builds the elicitation system prompt, calls the LLM with a synthetic
    instruction (not saved), and saves the assistant response as the first
    message in the conversation.
    """
    with tracer.start_as_current_span("story_evolution.generate_opening") as span:
        span.set_attribute("session_id", str(session.id))
        from app.config.personas import build_system_prompt, get_persona
        from app.models.legacy import Legacy

        # Load story content
        story_result = await db.execute(
            select(Story).where(Story.id == session.story_id)
        )
        story = story_result.scalar_one_or_none()
        if not story:
            logger.warning(
                "evolution.opening.story_not_found",
                extra={"session_id": str(session.id)},
            )
            return

        # Load legacy name
        legacy_result = await db.execute(
            select(StoryLegacy).where(
                StoryLegacy.story_id == session.story_id,
                StoryLegacy.role == "primary",
            )
        )
        primary = legacy_result.scalar_one_or_none()
        legacy_name = "the person"
        if primary:
            leg = await db.execute(select(Legacy).where(Legacy.id == primary.legacy_id))
            legacy = leg.scalar_one_or_none()
            if legacy:
                legacy_name = legacy.name

        # Get persona config for model_id
        conv_result = await db.execute(
            select(AIConversation).where(AIConversation.id == session.conversation_id)
        )
        conv = conv_result.scalar_one_or_none()
        persona_id = conv.persona_id if conv else "biographer"
        span.set_attribute("persona_id", persona_id)
        persona = get_persona(persona_id)
        if not persona:
            logger.warning(
                "evolution.opening.persona_not_found",
                extra={"persona_id": persona_id},
            )
            return

        # Best-effort graph context for enriched opening
        story_context = ""
        if graph_context_service and primary is not None:
            try:
                assembled = await graph_context_service.assemble_context(
                    query=story.content,
                    legacy_id=primary.legacy_id,
                    user_id=session.created_by,
                    persona_type=persona_id,
                    db=db,
                    token_budget=2000,
                    legacy_name=legacy_name,
                )
                story_context = assembled.formatted_context
                logger.info(
                    "evolution.opening.graph_context",
                    extra={
                        "session_id": str(session.id),
                        "intent": assembled.metadata.intent,
                        "embedding_count": assembled.metadata.embedding_count,
                        "graph_count": assembled.metadata.graph_count,
                    },
                )
            except Exception:
                logger.warning(
                    "evolution.opening.graph_context_failed",
                    extra={"session_id": str(session.id)},
                )

        # Best-effort relationship context
        relationship_context = ""
        try:
            from app.services import member_profile as member_profile_service
            from app.services.relationship_context import format_relationship_context

            primary_legacy_id = primary.legacy_id if primary else None
            if primary_legacy_id:
                profile = await member_profile_service.get_profile(
                    db, primary_legacy_id, session.created_by
                )
                relationship_context = format_relationship_context(profile, legacy_name)
        except Exception:
            logger.warning(
                "evolution.opening.relationship_context_failed",
                extra={"session_id": str(session.id)},
            )

        # Build system prompt with elicitation mode active
        system_prompt = build_system_prompt(
            persona_id=persona_id,
            legacy_name=legacy_name,
            story_context=story_context,
            relationship_context=relationship_context,
            elicitation_mode=True,
            original_story_text=story.content,
            include_graph_suggestions=bool(story_context),
        )
        if not system_prompt:
            return

        # Generate the opening message (collect streamed chunks)
        try:
            chunks: list[str] = []
            async with usage_scope(
                session.created_by,
                primary.legacy_id if primary else None,
                "story.evolution",
                model=persona.model_id,
            ):
                async for chunk in llm_provider.stream_generate(
                    messages=[{"role": "user", "content": _OPENING_INSTRUCTION}],
                    system_prompt=system_prompt,
                    model_id=persona.model_id,
                    max_tokens=persona.max_tokens,
                ):
                    chunks.append(chunk)

            opening_text = "".join(chunks).strip()
            if not opening_text:
                return

            # Save as assistant message (the synthetic user message is NOT saved)
            await memory.save_message(
                db=db,
                conversation_id=session.conversation_id,
                role="assistant",
                content=opening_text,
            )

            logger.info(
                "evolution.opening.generated",
                extra={
                    "session_id": str(session.id),
                    "length": len(opening_text),
                },
            )
        except Exception:
            # Opening message is best-effort — don't fail session creation
            logger.exception(
                "evolution.opening.generation_failed",
                extra={"session_id": str(session.id)},
            )


async def get_active_session(
    db: AsyncSession,
    story_id: uuid.UUID,
    user_id: uuid.UUID,
) -> StoryEvolutionSession | None:
    """Get the active (non-terminal) session for a story."""
    await _require_story_author(db, story_id, user_id)

    result = await db.execute(
        select(StoryEvolutionSession).where(
            StoryEvolutionSession.story_id == story_id,
            StoryEvolutionSession.phase.notin_(StoryEvolutionSession.TERMINAL_PHASES),
        )
    )
    return result.scalar_one_or_none()


async def _delete_draft_version(
    db: AsyncSession, session: StoryEvolutionSession
) -> None:
    """Delete the draft StoryVersion linked to a session, if one exists."""
    if session.draft_version_id:
        draft = await db.execute(
            select(StoryVersion).where(StoryVersion.id == session.draft_version_id)
        )
        draft_version = draft.scalar_one_or_none()
        if draft_version:
            await db.delete(draft_version)
        session.draft_version_id = None


async def _restore_base_version(
    db: AsyncSession,
    session: StoryEvolutionSession,
    user_id: uuid.UUID,
) -> None:
    """Restore story content to the base version recorded when the session started.

    If the story content is unchanged from the base version, this is a no-op.
    Otherwise it creates a new active version (preserving version history) and
    updates ``story.content`` to match the base version.
    """
    from app.services.story_version import get_active_version, get_next_version_number

    story_result = await db.execute(select(Story).where(Story.id == session.story_id))
    story = story_result.scalar_one_or_none()
    if not story:
        return

    # Look up the base version
    base_result = await db.execute(
        select(StoryVersion).where(
            StoryVersion.story_id == session.story_id,
            StoryVersion.version_number == session.base_version_number,
        )
    )
    base_version = base_result.scalar_one_or_none()
    if not base_version:
        logger.warning(
            "evolution.restore_base.version_not_found",
            extra={
                "session_id": str(session.id),
                "base_version_number": session.base_version_number,
            },
        )
        return

    # Skip if content hasn't changed
    if story.content == base_version.content and story.title == base_version.title:
        return

    # Deactivate current active version
    current_active = await get_active_version(db, session.story_id)
    if current_active:
        current_active.status = "inactive"

    # Create a new active version from the base content
    next_num = await get_next_version_number(db, session.story_id)
    restored = StoryVersion(
        story_id=session.story_id,
        version_number=next_num,
        title=base_version.title,
        content=base_version.content,
        status="active",
        source="session_discard",
        source_version=session.base_version_number,
        change_summary=f"Restored from version {session.base_version_number} (evolution session discarded)",
        created_by=user_id,
    )
    db.add(restored)
    await db.flush()

    # Update story to reflect restored content
    content_changes = story.content != base_version.content
    story.title = base_version.title
    story.content = base_version.content
    story.active_version_id = restored.id
    if content_changes:
        # The base text may show photos the story no longer has attached
        # (photo-intake D10). Adds only; notes story.updated itself.
        await db.flush()
        await sync_inline_attachments(db, story)

    logger.info(
        "evolution.restore_base.restored",
        extra={
            "session_id": str(session.id),
            "story_id": str(session.story_id),
            "base_version_number": session.base_version_number,
            "new_version_number": next_num,
        },
    )


async def discard_active_session(
    db: AsyncSession,
    story_id: uuid.UUID,
    user_id: uuid.UUID,
) -> DiscardSessionResult | None:
    """Discard the active (non-terminal) session for a story, if one exists.

    This does not require a session_id and is idempotent: if no active session
    exists it returns ``None`` rather than raising 404. This is the preferred
    endpoint for the evolution workspace "Discard session" button.

    If the story was a draft (never published), it is deleted entirely.
    Published stories are preserved with their content restored.
    """
    await _require_story_author(db, story_id, user_id)

    result = await db.execute(
        select(StoryEvolutionSession).where(
            StoryEvolutionSession.story_id == story_id,
            StoryEvolutionSession.phase.notin_(StoryEvolutionSession.TERMINAL_PHASES),
        )
    )
    session = result.scalar_one_or_none()

    if session is None:
        return None

    # Delete draft version if one exists
    await _delete_draft_version(db, session)

    # Load story to check status
    story_result = await db.execute(select(Story).where(Story.id == story_id))
    story = story_result.scalar_one_or_none()

    story_deleted = False
    teller_person_id = story.teller_person_id if story is not None else None
    if story is not None and story.status == "draft":
        # Draft stories are deleted entirely — they were never published.
        # Note the removal while the story's evidence still exists.
        await note_story_fanout(
            db, story.id, await story_legacy_ids(db, story.id), "story.removed"
        )
        await remove_story_knowledge(db, story.id)
        await db.delete(story)
        story_deleted = True
    else:
        # Restore story content to the version from before the session started
        await _restore_base_version(db, session, user_id)

    session.phase = "discarded"
    if story_deleted:
        # Detach the session object before commit so SQLAlchemy doesn't expire
        # its attributes and attempt a reload after the ON DELETE CASCADE
        # removes the row from the DB.
        db.expunge(session)
        # The draft may have been its teller's last use (design D6).
        await remove_unused_person(db, teller_person_id)
    await db.commit()
    if not story_deleted:
        await db.refresh(session)

    logger.info(
        "evolution.session.discarded_active",
        extra={
            "session_id": str(session.id),
            "story_id": str(story_id),
            "story_deleted": story_deleted,
        },
    )

    return DiscardSessionResult(session=session, story_deleted=story_deleted)


async def accept_session(
    db: AsyncSession,
    session_id: uuid.UUID,
    story_id: uuid.UUID,
    user_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    visibility: str | None = None,
    confirmed_audience: str | None = None,
) -> StoryEvolutionSession:
    """Accept the draft and complete the session.

    Publishing opens the story to its audience, so the capture rules run
    before anything changes: a captured story is never made public (422), and
    a ``confirmed_audience`` that no longer matches answers 409 with a fresh
    preview (``story-attachments`` design D1).
    """
    session = await _get_session(db, session_id, story_id, user_id)

    if session.is_terminal:
        raise HTTPException(
            status_code=422,
            detail="Cannot accept a session that is already terminal",
        )

    if not session.draft_version_id:
        raise HTTPException(
            status_code=422,
            detail="No draft to accept — save a draft first",
        )

    # Load draft version
    draft_result = await db.execute(
        select(StoryVersion).where(StoryVersion.id == session.draft_version_id)
    )
    draft_version = draft_result.scalar_one_or_none()
    if not draft_version:
        raise HTTPException(status_code=404, detail="Draft version not found")

    story_result = await db.execute(select(Story).where(Story.id == story_id))
    story_obj = story_result.scalar_one()

    await capture_rules.ensure_story_visibility_allowed(
        db, story_obj, visibility, surface="evolution_accept"
    )
    await story_audience.require_confirmed_audience(
        db,
        story_obj,
        confirmed_audience,
        visibility=visibility,
        legacy_ids=None,
        surface="evolution_accept",
    )

    draft_version.source_conversation_id = session.conversation_id

    # Promote the draft to active in place (design.md Decision 3a) --
    # deactivates the current active version, backfills a null
    # change_summary with the deterministic fallback, updates
    # story.title/content/active_version_id, clears
    # story.pending_edit_since, and schedules the post-commit change-summary
    # upgrade + reindex tasks the same way every other boundary does.
    await promote_draft_at_boundary(
        db=db,
        story=story_obj,
        draft=draft_version,
        reason="ai_rewrite_applied",
        user_id=user_id,
        background_tasks=background_tasks,
    )

    # Transition draft → published
    if story_obj.status == "draft":
        story_obj.status = "published"

    # Update visibility if provided
    if visibility is not None:
        story_obj.visibility = visibility

    # Publishing (or applying a draft) changes what the story's evidence shows.
    await note_story_fanout(
        db, story_id, await story_legacy_ids(db, story_id), "story.updated"
    )

    # Complete session
    session.phase = "completed"
    await db.commit()
    await db.refresh(session)

    # Publishing a draft that names a member makes it readable to them.
    if story_obj.teller_person_id is not None:
        await notify_named_tellers(db, story_ids=[story_id])

    logger.info(
        "evolution.session.completed",
        extra={
            "session_id": str(session_id),
            "version_id": str(draft_version.id),
        },
    )

    return session


async def save_draft(
    db: AsyncSession,
    session: StoryEvolutionSession,
    title: str,
    content: str,
    user_id: uuid.UUID,
    source: str = "story_evolution",
) -> StoryVersion:
    """Create or replace the draft StoryVersion for this session."""
    # Get next version number
    max_result = await db.execute(
        select(StoryVersion.version_number)
        .where(StoryVersion.story_id == session.story_id)
        .order_by(StoryVersion.version_number.desc())
        .limit(1)
    )
    max_version = max_result.scalar_one_or_none() or 0

    # Delete existing draft if any
    if session.draft_version_id:
        existing = await db.execute(
            select(StoryVersion).where(StoryVersion.id == session.draft_version_id)
        )
        old_draft = existing.scalar_one_or_none()
        if old_draft:
            await db.delete(old_draft)
            await db.flush()

    draft = StoryVersion(
        story_id=session.story_id,
        version_number=max_version + 1,
        title=title,
        content=content,
        status="draft",
        source=source,
        created_by=user_id,
    )
    db.add(draft)
    await db.flush()

    session.draft_version_id = draft.id
    await db.commit()
    await db.refresh(draft)

    return draft
