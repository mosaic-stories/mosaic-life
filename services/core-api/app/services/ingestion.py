"""Service for indexing story content into vector store."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING
from uuid import UUID

from opentelemetry import trace
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models.associations import StoryLegacy
from ..models.knowledge import KnowledgeAuditLog
from ..providers.registry import get_provider_registry
from .ai_usage import OPERATION_EMBEDDING, usage_scope
from .chunking import chunk_story

from .graph_sync import classify_story_person_edge
from .knowledge import (
    EntityMention,
    RelationshipMention,
    StoryKnowledge,
    relationship_predicate,
    replace_story_knowledge,
)

if TYPE_CHECKING:
    from .entity_extraction import ExtractedEntities

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.ingestion")

# Entities the extractor is less sure of than this are dropped.
_MIN_ENTITY_CONFIDENCE = 0.7


async def index_story_chunks(
    db: AsyncSession,
    story_id: UUID,
    content: str,
    legacy_id: UUID,
    visibility: str,
    author_id: UUID,
    user_id: UUID | None = None,
    story_title: str = "",
) -> int:
    """Index story content by chunking, embedding, and storing.

    This is the main ingestion entry point. It:
    1. Deletes any existing chunks for the story
    2. Chunks the content
    3. Generates embeddings via Bedrock Titan
    4. Stores chunks with embeddings
    5. Logs the operation for audit

    Args:
        db: Database session.
        story_id: Story being indexed.
        content: Story content to index.
        legacy_id: Legacy the story belongs to.
        visibility: Story visibility level.
        author_id: Story author ID.
        user_id: User who triggered indexing (for audit, defaults to author).

    Returns:
        Number of chunks created.
    """
    with tracer.start_as_current_span("ingestion.index_story") as span:
        span.set_attribute("story_id", str(story_id))
        span.set_attribute("content_length", len(content))

        # Wrap entire operation in a transaction for atomicity
        # If embedding or storage fails, delete is rolled back
        async with db.begin_nested():
            vector_store = get_provider_registry().get_vector_store()

            # 1. Delete existing chunks (for reindexing)
            old_count = await vector_store.delete_chunks_for_story(
                db=db, story_id=story_id
            )
            span.set_attribute("old_chunk_count", old_count)

            # 2. Chunk the content
            chunks = chunk_story(content)

            if not chunks:
                logger.info(
                    "ingestion.no_content",
                    extra={"story_id": str(story_id)},
                )
                return 0

            span.set_attribute("new_chunk_count", len(chunks))

            # 3. Generate embeddings
            embedding_provider = get_provider_registry().get_embedding_provider()
            actor_id = user_id or author_id
            async with usage_scope(actor_id, legacy_id, OPERATION_EMBEDDING):
                embeddings = await embedding_provider.embed_texts(chunks)

            # 4. Store chunks with embeddings
            chunks_with_embeddings = list(zip(chunks, embeddings))
            chunk_count = await vector_store.store_chunks(
                db=db,
                story_id=story_id,
                chunks=chunks_with_embeddings,
                legacy_id=legacy_id,
                visibility=visibility,
                author_id=author_id,
            )

            # 5. Create audit log entry
            action = "story_reindexed" if old_count > 0 else "story_indexed"
            audit_log = KnowledgeAuditLog(
                action=action,
                story_id=story_id,
                legacy_id=legacy_id,
                user_id=user_id or author_id,
                chunk_count=chunk_count,
                details={
                    "content_length": len(content),
                    "old_chunk_count": old_count,
                    "embedding_model": "amazon.titan-embed-text-v2:0",
                },
            )
            db.add(audit_log)

        # Commit the entire transaction
        await db.commit()

        logger.info(
            f"ingestion.{action}",
            extra={
                "story_id": str(story_id),
                "chunk_count": chunk_count,
                "old_chunk_count": old_count,
            },
        )

        # 6. Best-effort knowledge extraction (people, places, events, objects)
        try:
            settings = get_settings()
            if settings.knowledge_extraction_enabled:
                await _extract_story_knowledge(
                    db,
                    story_id=story_id,
                    content=content,
                    fallback_legacy_id=legacy_id,
                    story_title=story_title,
                    model_id=settings.entity_extraction_model_id,
                    user_id=user_id or author_id,
                )
        except Exception as exc:
            # Extraction is best-effort: never block or fail indexing, and a
            # failed run writes nothing (the story is left unstamped so the
            # backfill picks it up).
            logger.warning(
                "ingestion.entity_extraction_failed",
                extra={"story_id": str(story_id), "error": str(exc)},
            )

        return chunk_count


async def log_deletion_audit(
    db: AsyncSession,
    story_id: UUID,
    legacy_id: UUID,
    user_id: UUID,
    chunk_count: int,
) -> None:
    """Log a story deletion for audit purposes.

    Args:
        db: Database session.
        story_id: Deleted story ID.
        legacy_id: Legacy the story belonged to.
        user_id: User who deleted the story.
        chunk_count: Number of chunks that were deleted.
    """
    audit_log = KnowledgeAuditLog(
        action="story_deleted",
        story_id=story_id,
        legacy_id=legacy_id,
        user_id=user_id,
        chunk_count=chunk_count,
        details={"deletion_source": "user_request"},
    )
    db.add(audit_log)
    await db.commit()

    logger.info(
        "ingestion.story_deleted_audit",
        extra={
            "story_id": str(story_id),
            "user_id": str(user_id),
            "chunk_count": chunk_count,
        },
    )


async def _extract_story_knowledge(
    db: AsyncSession,
    *,
    story_id: UUID,
    content: str,
    fallback_legacy_id: UUID,
    story_title: str,
    model_id: str,
    user_id: UUID | None = None,
) -> None:
    """Extract entities once, then record them for every legacy of the story.

    ``user_id`` is the member the extraction is recorded against in the AI
    usage ledger; the backfill has no member and leaves it ``None``.

    Extraction errors propagate (``raise_on_error``) so a provider outage is
    never mistaken for "this story names nobody", which would erase the
    story's earlier evidence.
    """
    from .entity_extraction import EntityExtractionService

    llm_provider = get_provider_registry().get_llm_provider()
    extraction_service = EntityExtractionService(
        llm_provider=llm_provider, model_id=model_id
    )
    entities = await extraction_service.extract_entities(
        content,
        raise_on_error=True,
        user_id=user_id,
        legacy_id=fallback_legacy_id,
    )
    knowledge = _to_story_knowledge(
        entities.filter_by_confidence(_MIN_ENTITY_CONFIDENCE),
        story_title=story_title,
        model_id=model_id,
    )

    legacy_ids = list(
        (
            await db.execute(
                select(StoryLegacy.legacy_id)
                .where(StoryLegacy.story_id == story_id)
                .order_by(StoryLegacy.position, StoryLegacy.legacy_id)
            )
        )
        .scalars()
        .all()
    )
    if not legacy_ids:
        legacy_ids = [fallback_legacy_id]

    # Claims are legacy-scoped, so replace once per legacy; each call is its
    # own transaction and stamps the story, also when nothing was found.
    for lid in legacy_ids:
        await replace_story_knowledge(
            db, story_id=story_id, legacy_id=lid, knowledge=knowledge
        )


def _to_story_knowledge(
    entities: ExtractedEntities, *, story_title: str, model_id: str
) -> StoryKnowledge:
    """Map extractor output to knowledge-service mentions (design D1)."""
    mentions: list[EntityMention] = []

    for person in entities.people:
        edge = classify_story_person_edge(person.name, story_title, person.confidence)
        context = person.context.strip()
        mentions.append(
            EntityMention(
                type="person",
                name=person.name,
                role="about" if edge == "WRITTEN_ABOUT" else "mentions",
                confidence=person.confidence,
                relationship=(
                    RelationshipMention(relationship_predicate(context), context)
                    if context
                    else None
                ),
            )
        )
    for place in entities.places:
        mentions.append(
            EntityMention(
                type="place",
                name=place.name,
                role="set_at",
                confidence=place.confidence,
                attrs={"place_type": place.type, "location": place.location},
            )
        )
    for event in entities.events:
        mentions.append(
            EntityMention(
                type="event",
                name=event.name,
                role="references",
                confidence=event.confidence,
                attrs={"event_type": event.type, "date": event.date},
            )
        )
    for obj in entities.objects:
        mentions.append(
            EntityMention(
                type="object",
                name=obj.name,
                role="references",
                confidence=obj.confidence,
                attrs={"object_type": obj.type, "description": obj.context},
            )
        )
    return StoryKnowledge(entities=mentions, model_id=model_id)
