"""Every service call site records its model use in the AI usage ledger.

One test per call site: a row with the right operation, member and legacy lands
in ``ai_usage_events`` (design D8, option a). Route call sites (chat, seed,
rewrite) are in ``tests/routes/test_ai_usage_routes.py``.
"""

import json
from collections.abc import AsyncGenerator, Callable
from contextlib import AbstractContextManager
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.models.ai import AIConversation
from app.models.ai_usage import AIUsageEvent
from app.models.legacy import Legacy
from app.models.story import Story
from app.models.story_evolution import StoryEvolutionSession
from app.models.user import User
from app.schemas.retrieval import VisibilityFilter
from app.services import ai_usage
from app.services import memory as memory_service
from app.services.ai_usage import report_usage, wait_for_pending_usage_writes
from app.services.change_summary import generate_change_summary
from app.services.context_extractor import ContextExtractor
from app.services.entity_extraction import EntityExtractionService
from app.services.ingestion import index_story_chunks
from app.services.intent_analyzer import IntentAnalyzer
from app.services.retrieval import retrieve_context
from app.services.story_evolution import generate_opening_message


@pytest.fixture
def ledger(db_engine: AsyncEngine) -> Callable[[], AbstractContextManager[Any]]:
    """Point the scope-exit writer at the test database."""
    factory = async_sessionmaker(
        bind=db_engine, class_=AsyncSession, expire_on_commit=False
    )

    async def fresh_session() -> AsyncGenerator[AsyncSession, None]:
        async with factory() as session:
            yield session

    return lambda: patch.object(ai_usage, "get_db_for_background", fresh_session)


async def _rows(db: AsyncSession) -> list[AIUsageEvent]:
    await wait_for_pending_usage_writes()
    result = await db.execute(
        select(AIUsageEvent)
        .order_by(AIUsageEvent.id)
        .execution_options(populate_existing=True)
    )
    return list(result.scalars().all())


class FakeLLM:
    """An LLM provider that streams ``text`` and reports usage like an adapter."""

    def __init__(self, text: str, usage: tuple[int, int] = (11, 22)) -> None:
        self.text = text
        self.usage = usage

    async def stream_generate(self, **_: Any) -> AsyncGenerator[str, None]:
        yield self.text
        report_usage("fake", "fake-model", self.usage[0], self.usage[1])


def _assert_row(
    rows: list[AIUsageEvent], operation: str, user: User, legacy: Legacy
) -> None:
    assert [r.operation for r in rows] == [operation]
    assert rows[0].user_id == user.id
    assert rows[0].legacy_id == legacy.id


class TestServiceCallSites:
    @pytest.mark.asyncio
    async def test_change_summary(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        ledger: Callable[[], AbstractContextManager[Any]],
    ) -> None:
        with (
            ledger(),
            patch("app.services.change_summary.get_provider_registry") as registry,
        ):
            registry.return_value.get_llm_provider.return_value = FakeLLM("Tidied up")
            summary = await generate_change_summary(
                old_content="a",
                new_content="b",
                user_id=test_user.id,
                story_id=uuid4(),
                version_id=uuid4(),
                legacy_id=test_legacy.id,
            )

        assert summary == "Tidied up"
        rows = await _rows(db_session)
        _assert_row(rows, "story.change_summary", test_user, test_legacy)
        assert (rows[0].input_tokens, rows[0].output_tokens) == (11, 22)

    @pytest.mark.asyncio
    async def test_intent_analysis(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        ledger: Callable[[], AbstractContextManager[Any]],
    ) -> None:
        payload = json.dumps({"intent": "general", "entities": {}, "confidence": 0.9})
        analyzer = IntentAnalyzer(FakeLLM(payload), "intent-model")  # type: ignore[arg-type]

        with ledger():
            await analyzer.analyze(
                "Who was she?",
                "Test Legacy",
                user_id=test_user.id,
                legacy_id=test_legacy.id,
            )

        _assert_row(await _rows(db_session), "intent.analyze", test_user, test_legacy)

    @pytest.mark.asyncio
    async def test_intent_analysis_without_member_records_nothing(
        self,
        db_session: AsyncSession,
        ledger: Callable[[], AbstractContextManager[Any]],
    ) -> None:
        payload = json.dumps({"intent": "general", "entities": {}, "confidence": 0.9})
        analyzer = IntentAnalyzer(FakeLLM(payload), "intent-model")  # type: ignore[arg-type]

        with ledger():
            await analyzer.analyze("Who was she?", "Test Legacy")

        assert await _rows(db_session) == []

    @pytest.mark.asyncio
    async def test_knowledge_extraction(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        ledger: Callable[[], AbstractContextManager[Any]],
    ) -> None:
        service = EntityExtractionService(FakeLLM("{}"), "extract-model")  # type: ignore[arg-type]

        with ledger():
            await service.extract_entities(
                "Uncle Jim lived in Chicago.",
                user_id=test_user.id,
                legacy_id=test_legacy.id,
            )

        _assert_row(
            await _rows(db_session), "knowledge.extract", test_user, test_legacy
        )

    @pytest.mark.asyncio
    async def test_indexing_a_story_records_embedding_and_extraction_for_the_author(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        from app.adapters.storytelling import PostgresVectorStoreAdapter

        # Indexing runs inside a savepoint on the test's one SQLite connection,
        # which a second session's commit would release. Capture the records
        # the scopes write instead of writing them.
        written: list[ai_usage.UsageRecord] = []

        async def capture(records: list[ai_usage.UsageRecord]) -> None:
            written.extend(records)

        async def embed(texts: list[str]) -> list[list[float]]:
            report_usage("fake", "embed-model", 5, None)
            return [[0.1] * 1024 for _ in texts]

        embedding_provider = MagicMock()
        embedding_provider.embed_texts = embed

        with (
            patch.object(ai_usage, "_write_records", capture),
            patch("app.services.ingestion.get_settings") as settings,
            patch("app.services.ingestion.get_provider_registry") as registry,
        ):
            settings.return_value.knowledge_extraction_enabled = True
            settings.return_value.entity_extraction_model_id = "extract-model"
            registry.return_value.get_embedding_provider.return_value = (
                embedding_provider
            )
            registry.return_value.get_vector_store.return_value = (
                PostgresVectorStoreAdapter()
            )
            registry.return_value.get_llm_provider.return_value = FakeLLM("{}")
            await index_story_chunks(
                db=db_session,
                story_id=test_story.id,
                content="Uncle Jim lived in Chicago.",
                legacy_id=test_legacy.id,
                visibility=test_story.visibility,
                author_id=test_user.id,
                user_id=test_user.id,
                story_title="Jim",
            )

        await wait_for_pending_usage_writes()
        assert sorted(r.operation for r in written) == [
            "embedding",
            "knowledge.extract",
        ]
        assert {r.user_id for r in written} == {test_user.id}
        assert {r.legacy_id for r in written} == {test_legacy.id}
        embedding = next(r for r in written if r.operation == "embedding")
        assert embedding.input_tokens == 5

    @pytest.mark.asyncio
    async def test_retrieval_embedding(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        ledger: Callable[[], AbstractContextManager[Any]],
    ) -> None:
        fake_db = MagicMock()
        fake_db.execute = AsyncMock(
            return_value=MagicMock(fetchall=MagicMock(return_value=[]))
        )
        embedding_provider = MagicMock()
        embedding_provider.embed_texts = AsyncMock(return_value=[[0.1] * 1024])

        with (
            ledger(),
            patch("app.services.retrieval.get_provider_registry") as registry,
            patch(
                "app.services.retrieval.resolve_visibility_filter",
                AsyncMock(
                    return_value=VisibilityFilter(
                        allowed_visibilities=["public"],
                        personal_author_id=test_user.id,
                    )
                ),
            ),
            patch(
                "app.services.retrieval.get_linked_legacy_filters",
                AsyncMock(return_value=[]),
            ),
        ):
            registry.return_value.get_embedding_provider.return_value = (
                embedding_provider
            )
            chunks = await retrieve_context(
                fake_db, "Who was she?", test_legacy.id, test_user.id
            )

        assert chunks == []
        _assert_row(await _rows(db_session), "embedding", test_user, test_legacy)

    @pytest.mark.asyncio
    async def test_summary_embedding(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        ledger: Callable[[], AbstractContextManager[Any]],
    ) -> None:
        from app.models.ai import AIMessage

        conversation = AIConversation(user_id=test_user.id, persona_id="biographer")
        db_session.add(conversation)
        await db_session.flush()
        for i in range(memory_service.SUMMARIZATION_THRESHOLD + 1):
            db_session.add(
                AIMessage(
                    conversation_id=conversation.id,
                    role="user" if i % 2 == 0 else "assistant",
                    content=f"Message {i}",
                )
            )
        await db_session.commit()

        summary = json.dumps({"summary": "They talked.", "facts": []})
        with (
            ledger(),
            patch.object(
                memory_service,
                "_call_summarize_llm",
                AsyncMock(return_value=summary),
            ),
            patch.object(
                memory_service, "_embed_text", AsyncMock(return_value=[0.1] * 1024)
            ),
        ):
            await memory_service.maybe_summarize(
                db=db_session,
                conversation_id=conversation.id,
                user_id=test_user.id,
                legacy_id=test_legacy.id,
            )

        _assert_row(await _rows(db_session), "embedding", test_user, test_legacy)

    @pytest.mark.asyncio
    async def test_context_extraction(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story: Story,
        ledger: Callable[[], AbstractContextManager[Any]],
    ) -> None:
        payload = json.dumps({"summary": "A story.", "facts": []})
        extractor = ContextExtractor(FakeLLM(payload), "context-model")  # type: ignore[arg-type]

        with ledger():
            await extractor.extract_from_story(
                db=db_session,
                story_id=test_story.id,
                user_id=test_user.id,
                story_content=test_story.content,
            )

        _assert_row(
            await _rows(db_session), "story.context_extract", test_user, test_legacy
        )

    @pytest.mark.asyncio
    async def test_evolution_opening_message(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story: Story,
        ledger: Callable[[], AbstractContextManager[Any]],
    ) -> None:
        conversation = AIConversation(user_id=test_user.id, persona_id="biographer")
        db_session.add(conversation)
        await db_session.flush()
        session = StoryEvolutionSession(
            story_id=test_story.id,
            base_version_number=1,
            conversation_id=conversation.id,
            created_by=test_user.id,
        )
        db_session.add(session)
        await db_session.commit()

        memory = SimpleNamespace(save_message=AsyncMock())
        with ledger():
            await generate_opening_message(
                db=db_session,
                session=session,
                llm_provider=FakeLLM("Welcome."),  # type: ignore[arg-type]
                memory=memory,  # type: ignore[arg-type]
            )

        memory.save_message.assert_awaited_once()
        _assert_row(await _rows(db_session), "story.evolution", test_user, test_legacy)
