"""Knowledge backfill: gather knowledge from stories saved before gathering existed.

Core loop behind ``scripts/backfill_entities.py`` (design D6, Risks: backfill).
Every story goes through the same write path as a save
(``ingestion._extract_story_knowledge`` -> ``replace_story_knowledge``), so the
run is idempotent: entities and claims are upserted by key, a story's evidence
is replaced rather than appended, extraction never touches ``status``, and
review marks are never read or written here. Running it again over the same
stories changes nothing.

The default pass selects published stories that have not been through
extraction (``knowledge_extracted_at`` is null), which also repairs extractions
lost to a restart. Model calls run one story at a time behind the AI
concurrency guard; a failure on one story is logged and skipped.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from uuid import UUID

from opentelemetry import trace
from sqlalchemy import Select, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..models.associations import StoryLegacy
from ..models.story import Story
from ..observability.metrics import KNOWLEDGE_BACKFILL_STORIES
from .ai_concurrency import AIConcurrencyLimitError, ai_concurrency_guard

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.knowledge")

# The guard is keyed per user; the backfill is not a user, so it holds one
# fixed key and bucket, which keeps its model calls strictly sequential.
BACKFILL_GUARD_KEY = UUID(int=0)
BACKFILL_GUARD_BUCKET = "knowledge_backfill"
BACKFILL_GUARD_LIMIT = 1

OUTCOME_SUCCEEDED = "succeeded"
OUTCOME_FAILED = "failed"
OUTCOME_SKIPPED = "skipped"


@dataclass
class BackfillResult:
    """What a backfill run selected and did."""

    selected: int = 0
    succeeded: int = 0
    failed: int = 0
    skipped: int = 0
    dry_run: bool = False


def _eligible_stories(
    *, legacy_id: UUID | None, include_processed: bool, limit: int | None
) -> Select[tuple[UUID]]:
    """Select the ids of stories to process, oldest first."""
    association = StoryLegacy.story_id == Story.id
    if legacy_id is not None:
        association = association & (StoryLegacy.legacy_id == legacy_id)

    stmt = (
        select(Story.id)
        .where(
            Story.status == "published",
            func.length(func.trim(Story.content)) > 0,
            exists().where(association),
        )
        .order_by(Story.created_at, Story.id)
    )
    if not include_processed:
        stmt = stmt.where(Story.knowledge_extracted_at.is_(None))
    if limit is not None:
        stmt = stmt.limit(limit)
    return stmt


async def select_story_ids(
    db: AsyncSession,
    *,
    legacy_id: UUID | None = None,
    include_processed: bool = False,
    limit: int | None = None,
) -> list[UUID]:
    """Ids of the stories a backfill with these options would process."""
    result = await db.execute(
        _eligible_stories(
            legacy_id=legacy_id, include_processed=include_processed, limit=limit
        )
    )
    return list(result.scalars().all())


async def _process_story(
    session_factory: async_sessionmaker[AsyncSession],
    story_id: UUID,
    *,
    model_id: str,
) -> tuple[str, UUID | None]:
    """Extract one story. Returns its outcome and the legacy it was filed under."""
    # Imported here: ingestion pulls in the provider registry and the LLM stack.
    from .ingestion import _extract_story_knowledge

    async with session_factory() as db:
        story = await db.get(Story, story_id)
        if story is None or not story.content.strip():
            return OUTCOME_SKIPPED, None

        legacy_id = (
            await db.execute(
                select(StoryLegacy.legacy_id)
                .where(StoryLegacy.story_id == story_id)
                .order_by(
                    (StoryLegacy.role != "primary"),
                    StoryLegacy.position,
                    StoryLegacy.legacy_id,
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if legacy_id is None:
            return OUTCOME_SKIPPED, None

        try:
            async with ai_concurrency_guard(
                BACKFILL_GUARD_KEY,
                bucket=BACKFILL_GUARD_BUCKET,
                limit=BACKFILL_GUARD_LIMIT,
            ):
                await _extract_story_knowledge(
                    db,
                    story_id=story_id,
                    content=story.content,
                    fallback_legacy_id=legacy_id,
                    story_title=story.title,
                    model_id=model_id,
                )
        except Exception:
            await db.rollback()
            raise
        return OUTCOME_SUCCEEDED, legacy_id


async def run_backfill(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    model_id: str,
    dry_run: bool = False,
    limit: int | None = None,
    legacy_id: UUID | None = None,
    include_processed: bool = False,
    delay_seconds: float = 0.0,
) -> BackfillResult:
    """Gather knowledge from existing stories.

    With ``dry_run`` the stories are only counted: nothing is written and no
    model is called. ``include_processed`` (the CLI's ``--all``) reprocesses
    stories that already have ``knowledge_extracted_at`` set. Per-story
    failures are logged and counted, never raised.
    """
    async with session_factory() as db:
        story_ids = await select_story_ids(
            db, legacy_id=legacy_id, include_processed=include_processed, limit=limit
        )

    result = BackfillResult(selected=len(story_ids), dry_run=dry_run)
    base_extra = {"legacy_id": str(legacy_id) if legacy_id else None}
    if dry_run:
        logger.info(
            "knowledge.backfill.progress",
            extra={**base_extra, "phase": "dry_run", "total": result.selected},
        )
        return result

    total = result.selected
    for index, story_id in enumerate(story_ids, 1):
        outcome = OUTCOME_FAILED
        story_legacy_id: UUID | None = None
        error: str | None = None
        with tracer.start_as_current_span("knowledge.backfill.story") as span:
            span.set_attribute("story_id", str(story_id))
            try:
                outcome, story_legacy_id = await _process_story(
                    session_factory, story_id, model_id=model_id
                )
            except AIConcurrencyLimitError as exc:
                error = f"concurrency limit: {exc}"
            except Exception as exc:  # per-story failures never abort the run
                error = str(exc)
            span.set_attribute("outcome", outcome)
            if story_legacy_id is not None:
                span.set_attribute("legacy_id", str(story_legacy_id))

        KNOWLEDGE_BACKFILL_STORIES.labels(outcome=outcome).inc()
        if outcome == OUTCOME_SUCCEEDED:
            result.succeeded += 1
        elif outcome == OUTCOME_SKIPPED:
            result.skipped += 1
        else:
            result.failed += 1
            logger.warning(
                "knowledge.backfill.story_failed",
                extra={"story_id": str(story_id), "error": error},
            )

        logger.info(
            "knowledge.backfill.progress",
            extra={
                "legacy_id": str(story_legacy_id or legacy_id or ""),
                "story_id": str(story_id),
                "outcome": outcome,
                "processed": index,
                "total": total,
                "succeeded": result.succeeded,
                "failed": result.failed,
                "skipped": result.skipped,
            },
        )

        if delay_seconds and index < total:
            # Spread model calls out to stay clear of provider throttling.
            await asyncio.sleep(delay_seconds)

    return result
