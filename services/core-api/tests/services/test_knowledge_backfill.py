"""Tests for the knowledge backfill (``app.services.knowledge_backfill``)."""

import logging
from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.associations import StoryLegacy
from app.models.knowledge_graph import KgClaim, KgClaimEvidence, KgClaimVote, KgNode
from app.models.legacy import Legacy
from app.models.story import Story
from app.models.user import User
from app.observability.metrics import KNOWLEDGE_BACKFILL_STORIES
from app.services import knowledge as k
from app.services.entity_extraction import ExtractedEntities, ExtractedEntity
from app.services.knowledge_backfill import run_backfill, select_story_ids

MODEL = "test-model"


def _entities() -> ExtractedEntities:
    return ExtractedEntities(
        people=[
            ExtractedEntity(
                name="Aunt Rose", context="mother's sister", confidence=0.9
            ),
            ExtractedEntity(name="Barely Mentioned", confidence=0.3),
        ],
        places=[ExtractedEntity(name="Springfield", confidence=0.8)],
    )


@pytest.fixture
def extractor() -> Iterator[AsyncMock]:
    """Stub the language model: every story names Aunt Rose and Springfield."""
    mock = AsyncMock(return_value=_entities())
    with (
        patch("app.services.ingestion.get_provider_registry") as registry,
        patch(
            "app.services.entity_extraction.EntityExtractionService.extract_entities",
            mock,
        ),
    ):
        registry.return_value = MagicMock()
        yield mock


@pytest.fixture
def factory(db_session: AsyncSession) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=db_session.bind, class_=AsyncSession, expire_on_commit=False
    )


async def _backfill(factory: async_sessionmaker[AsyncSession], **kwargs: object):  # type: ignore[no-untyped-def]
    return await run_backfill(factory, model_id=MODEL, **kwargs)  # type: ignore[arg-type]


async def _count(db: AsyncSession, model: type) -> int:
    return (await db.execute(select(func.count()).select_from(model))).scalar_one()


async def _counts(db: AsyncSession) -> tuple[int, int, int, int]:
    return (
        await _count(db, KgNode),
        await _count(db, KgClaim),
        await _count(db, KgClaimEvidence),
        await _count(db, KgClaimVote),
    )


async def _stamped(db: AsyncSession, story_id: UUID) -> bool:
    row = (
        await db.execute(
            select(Story.knowledge_extracted_at)
            .where(Story.id == story_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    return row is not None


class TestDryRun:
    @pytest.mark.asyncio
    async def test_reports_count_and_writes_nothing(
        self,
        db_session: AsyncSession,
        factory: async_sessionmaker[AsyncSession],
        extractor: AsyncMock,
        test_story: Story,
        test_story_public: Story,
    ) -> None:
        story_ids = [test_story.id, test_story_public.id]

        result = await _backfill(factory, dry_run=True)

        assert result.dry_run is True
        assert result.selected == 2
        assert result.succeeded == 0
        extractor.assert_not_called()
        assert await _counts(db_session) == (0, 0, 0, 0)
        for story_id in story_ids:
            assert not await _stamped(db_session, story_id)


class TestSelection:
    @pytest.mark.asyncio
    async def test_default_pass_skips_processed_drafts_and_blank_stories(
        self,
        db_session: AsyncSession,
        test_story: Story,
        test_story_public: Story,
        test_story_private: Story,
        test_legacy: Legacy,
        test_user: User,
    ) -> None:
        test_story_public.knowledge_extracted_at = func.now()
        test_story_private.status = "draft"
        blank = Story(
            author_id=test_user.id,
            title="Blank",
            content="   ",
            visibility="private",
        )
        db_session.add(blank)
        await db_session.flush()
        db_session.add(StoryLegacy(story_id=blank.id, legacy_id=test_legacy.id))
        await db_session.commit()

        default = await select_story_ids(db_session)
        everything = await select_story_ids(db_session, include_processed=True)

        assert default == [test_story.id]
        assert set(everything) == {test_story.id, test_story_public.id}

    @pytest.mark.asyncio
    async def test_limit_and_legacy_filter(
        self,
        db_session: AsyncSession,
        test_story: Story,
        test_story_public: Story,
        test_legacy: Legacy,
        test_legacy_2: Legacy,
    ) -> None:
        db_session.add(
            StoryLegacy(
                story_id=test_story_public.id,
                legacy_id=test_legacy_2.id,
                role="primary",
            )
        )
        await db_session.commit()

        assert len(await select_story_ids(db_session, limit=1)) == 1
        in_legacy_2 = await select_story_ids(db_session, legacy_id=test_legacy_2.id)
        assert test_story_public.id in in_legacy_2
        assert test_story.id not in in_legacy_2

    @pytest.mark.asyncio
    async def test_story_without_a_legacy_is_not_selected(
        self, db_session: AsyncSession, test_user: User
    ) -> None:
        db_session.add(
            Story(
                author_id=test_user.id,
                title="Orphan",
                content="Content",
                visibility="private",
            )
        )
        await db_session.commit()

        assert await select_story_ids(db_session) == []


class TestRun:
    @pytest.mark.asyncio
    async def test_processes_stories_and_stamps_them(
        self,
        db_session: AsyncSession,
        factory: async_sessionmaker[AsyncSession],
        extractor: AsyncMock,
        test_story: Story,
        test_story_public: Story,
    ) -> None:
        result = await _backfill(factory)

        assert (result.selected, result.succeeded, result.failed) == (2, 2, 0)
        assert extractor.await_count == 2
        # subject + Aunt Rose + Springfield; the low-confidence mention is dropped.
        names = (await db_session.execute(select(KgNode.name))).scalars().all()
        assert sorted(names) == ["Aunt Rose", "Springfield", "Test Legacy"]
        assert await _stamped(db_session, test_story.id)
        assert await _stamped(db_session, test_story_public.id)

        # Nothing left for the default pass.
        again = await _backfill(factory)
        assert again.selected == 0

    @pytest.mark.asyncio
    async def test_failure_is_skipped_and_the_run_continues(
        self,
        db_session: AsyncSession,
        factory: async_sessionmaker[AsyncSession],
        extractor: AsyncMock,
        test_story: Story,
        test_story_public: Story,
    ) -> None:
        extractor.side_effect = [RuntimeError("bedrock down"), _entities()]
        story_ids = {test_story.id, test_story_public.id}

        result = await _backfill(factory)

        assert (result.selected, result.succeeded, result.failed) == (2, 1, 1)
        # The failed story stays unstamped, so the next default pass retries it.
        unstamped = {sid for sid in story_ids if not await _stamped(db_session, sid)}
        assert len(unstamped) == 1
        assert set(await select_story_ids(db_session)) == unstamped

    @pytest.mark.asyncio
    async def test_emits_metrics_and_progress_events(
        self,
        factory: async_sessionmaker[AsyncSession],
        extractor: AsyncMock,
        test_story: Story,
        test_story_public: Story,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        extractor.side_effect = [_entities(), RuntimeError("boom")]
        before = {
            o: KNOWLEDGE_BACKFILL_STORIES.labels(outcome=o)._value.get()
            for o in ("succeeded", "failed")
        }

        with caplog.at_level(logging.INFO, logger="app.services.knowledge_backfill"):
            await _backfill(factory)

        after = {
            o: KNOWLEDGE_BACKFILL_STORIES.labels(outcome=o)._value.get()
            for o in ("succeeded", "failed")
        }
        assert after["succeeded"] == before["succeeded"] + 1
        assert after["failed"] == before["failed"] + 1
        progress = [
            r for r in caplog.records if r.getMessage() == "knowledge.backfill.progress"
        ]
        assert [(r.processed, r.total) for r in progress] == [(1, 2), (2, 2)]  # type: ignore[attr-defined]
        assert progress[-1].failed == 1  # type: ignore[attr-defined]


class TestIdempotence:
    @pytest.mark.asyncio
    async def test_running_twice_changes_no_counts_and_keeps_every_mark(
        self,
        db_session: AsyncSession,
        factory: async_sessionmaker[AsyncSession],
        extractor: AsyncMock,
        test_story: Story,
        test_story_public: Story,
        test_user: User,
        test_user_2: User,
    ) -> None:
        user_ids = (test_user.id, test_user_2.id)
        await _backfill(factory)
        rose_identity = (
            await db_session.execute(
                select(KgClaim.id)
                .join(KgNode, KgNode.id == KgClaim.subject_node_id)
                .where(KgClaim.predicate == "is_a", KgNode.name == "Aunt Rose")
            )
        ).scalar_one()
        family = (
            await db_session.execute(
                select(KgClaim.id).where(KgClaim.predicate != "is_a")
            )
        ).scalar_one()
        await k.confirm_claim(db_session, rose_identity, user_ids[0])
        await k.dispute_claim(db_session, family, user_ids[1])
        await k.confirm_claim(db_session, family, user_ids[0])
        before_counts = await _counts(db_session)
        before_marks = sorted(
            (str(v.claim_id), str(v.user_id), v.vote)
            for v in (await db_session.execute(select(KgClaimVote))).scalars()
        )
        before_status = {
            c.id: c.status
            for c in (
                await db_session.execute(
                    select(KgClaim).execution_options(populate_existing=True)
                )
            ).scalars()
        }
        assert before_counts[3] == 3

        # The second run reprocesses every story (--all) and must change nothing.
        second = await _backfill(factory, include_processed=True)

        assert (second.selected, second.succeeded, second.failed) == (2, 2, 0)
        assert await _counts(db_session) == before_counts
        after_marks = sorted(
            (str(v.claim_id), str(v.user_id), v.vote)
            for v in (await db_session.execute(select(KgClaimVote))).scalars()
        )
        assert after_marks == before_marks
        after_status = {
            c.id: c.status
            for c in (
                await db_session.execute(
                    select(KgClaim).execution_options(populate_existing=True)
                )
            ).scalars()
        }
        assert after_status == before_status
        assert after_status[family] == "disputed"
        assert after_status[rose_identity] == "confirmed"
