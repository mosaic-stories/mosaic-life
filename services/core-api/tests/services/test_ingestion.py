"""Tests for ingestion service."""

import json
from collections.abc import Sequence
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.ai import AIProviderError
from app.adapters.storytelling import PostgresVectorStoreAdapter
from app.models.associations import StoryLegacy
from app.models.knowledge_graph import KgClaim, KgClaimEvidence, KgNode
from app.models.legacy import Legacy
from app.models.story import Story
from app.models.user import User
from app.services.ingestion import (
    index_story_chunks,
    log_deletion_audit,
)
from app.services.retrieval import count_chunks_for_story


def _mock_ingestion_registry(
    mock_registry: AsyncMock,
    embedding_vectors: list[list[float]] | None = None,
) -> AsyncMock:
    embedding_provider = AsyncMock()
    if embedding_vectors is not None:
        embedding_provider.embed_texts = AsyncMock(return_value=embedding_vectors)
    mock_registry.return_value.get_embedding_provider.return_value = embedding_provider
    mock_registry.return_value.get_vector_store.return_value = (
        PostgresVectorStoreAdapter()
    )
    return embedding_provider


class TestIndexStoryChunks:
    """Tests for story indexing."""

    @pytest.mark.asyncio
    async def test_index_story_creates_chunks(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        """Test indexing a story creates chunks."""
        # Mock the embedding call
        with patch("app.services.ingestion.get_provider_registry") as mock_registry:
            _mock_ingestion_registry(
                mock_registry,
                embedding_vectors=[[0.1] * 1024],  # One chunk
            )

            chunk_count = await index_story_chunks(
                db=db_session,
                story_id=test_story.id,
                content="Short story content.",
                legacy_id=test_legacy.id,
                visibility=test_story.visibility,
                author_id=test_user.id,
            )

        assert chunk_count == 1
        count = await count_chunks_for_story(db_session, test_story.id)
        assert count == 1

    @pytest.mark.asyncio
    async def test_reindex_replaces_existing_chunks(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        """Test reindexing deletes old chunks and creates new."""
        with patch("app.services.ingestion.get_provider_registry") as mock_registry:
            mock_adapter = _mock_ingestion_registry(
                mock_registry,
                embedding_vectors=[[0.1] * 1024],
            )

            # Index first time
            count1 = await index_story_chunks(
                db=db_session,
                story_id=test_story.id,
                content="Original content.",
                legacy_id=test_legacy.id,
                visibility=test_story.visibility,
                author_id=test_user.id,
            )

            assert count1 == 1
            count_first = await count_chunks_for_story(db_session, test_story.id)
            assert count_first == 1

            # Reindex with longer content that will create more chunks
            # Create content long enough to be split into multiple chunks
            # Each chunk needs ~500 tokens = ~2000 chars
            long_paragraph = " ".join(["This is a sentence."] * 150)
            content_with_2_chunks = f"{long_paragraph}\n\n{long_paragraph}"

            # Mock will return embeddings for however many chunks are created
            mock_adapter.embed_texts = AsyncMock(
                side_effect=lambda texts: [
                    [0.1 * (i + 1)] * 1024 for i in range(len(texts))
                ]
            )

            count2 = await index_story_chunks(
                db=db_session,
                story_id=test_story.id,
                content=content_with_2_chunks,
                legacy_id=test_legacy.id,
                visibility=test_story.visibility,
                author_id=test_user.id,
            )

        # Should have at least 1 chunk (could be 1 or 2 depending on chunking)
        assert count2 >= 1
        count_second = await count_chunks_for_story(db_session, test_story.id)
        # Should only have new chunks, not old + new
        assert count_second == count2
        # Verify old chunks were replaced, not added to
        assert count_second >= 1

    @pytest.mark.asyncio
    async def test_empty_content_creates_no_chunks(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        """Test empty content creates no chunks."""
        with patch("app.services.ingestion.get_provider_registry") as mock_registry:
            mock_adapter = _mock_ingestion_registry(mock_registry)

            chunk_count = await index_story_chunks(
                db=db_session,
                story_id=test_story.id,
                content="",
                legacy_id=test_legacy.id,
                visibility=test_story.visibility,
                author_id=test_user.id,
            )

            # embed_texts should not have been called
            mock_adapter.embed_texts.assert_not_called()

        assert chunk_count == 0
        count = await count_chunks_for_story(db_session, test_story.id)
        assert count == 0

    @pytest.mark.asyncio
    async def test_index_story_creates_audit_log(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        """Test indexing creates audit log entry."""
        from sqlalchemy import select

        from app.models.knowledge import KnowledgeAuditLog

        with patch("app.services.ingestion.get_provider_registry") as mock_registry:
            _mock_ingestion_registry(
                mock_registry,
                embedding_vectors=[[0.1] * 1024],
            )

            await index_story_chunks(
                db=db_session,
                story_id=test_story.id,
                content="Test content.",
                legacy_id=test_legacy.id,
                visibility=test_story.visibility,
                author_id=test_user.id,
            )

        # Check audit log was created
        result = await db_session.execute(
            select(KnowledgeAuditLog).where(KnowledgeAuditLog.story_id == test_story.id)
        )
        audit_log = result.scalar_one_or_none()

        assert audit_log is not None
        assert audit_log.action == "story_indexed"
        assert audit_log.legacy_id == test_legacy.id
        assert audit_log.user_id == test_user.id
        assert audit_log.chunk_count == 1


class TestLogDeletionAudit:
    """Tests for deletion audit logging."""

    @pytest.mark.asyncio
    async def test_log_deletion_audit_creates_entry(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
    ) -> None:
        """Test logging deletion creates audit entry."""
        from sqlalchemy import select

        from app.models.knowledge import KnowledgeAuditLog

        story_id = uuid4()

        await log_deletion_audit(
            db=db_session,
            story_id=story_id,
            legacy_id=test_legacy.id,
            user_id=test_user.id,
            chunk_count=5,
        )

        # Check audit log was created
        result = await db_session.execute(
            select(KnowledgeAuditLog).where(KnowledgeAuditLog.story_id == story_id)
        )
        audit_log = result.scalar_one_or_none()

        assert audit_log is not None
        assert audit_log.action == "story_deleted"
        assert audit_log.story_id == story_id
        assert audit_log.legacy_id == test_legacy.id
        assert audit_log.user_id == test_user.id
        assert audit_log.chunk_count == 5
        assert audit_log.details.get("deletion_source") == "user_request"


_EXTRACTION = {
    "people": [
        {"name": "Uncle Jim", "context": "uncle", "confidence": 0.8},
        {"name": "Sarah", "context": "", "confidence": 0.95},
        {"name": "Vague Pal", "context": "friend", "confidence": 0.5},
    ],
    "places": [
        {"name": "Chicago", "type": "city", "location": "IL", "confidence": 0.9}
    ],
    "events": [
        {"name": "Graduation", "type": "education", "date": "1999", "confidence": 0.8}
    ],
    "objects": [{"name": "Pocket Watch", "type": "heirloom", "confidence": 0.75}],
    "time_references": [],
}


def _llm_returning(payload: dict[str, object]) -> AsyncMock:
    llm = AsyncMock()
    llm.stream_generate = Mock(
        side_effect=lambda **_: _async_iter([json.dumps(payload)])
    )
    return llm


def _failing_llm() -> AsyncMock:
    async def _boom(**_: object):
        raise AIProviderError("model unavailable", code="unavailable")
        yield ""  # pragma: no cover - makes this an async generator

    llm = AsyncMock()
    llm.stream_generate = Mock(side_effect=lambda **_: _boom())
    return llm


async def _index(
    db: AsyncSession,
    story: Story,
    legacy: Legacy,
    user: User,
    llm: AsyncMock,
    *,
    enabled: bool = True,
) -> int:
    with (
        patch("app.services.ingestion.get_settings") as mock_settings,
        patch("app.services.ingestion.get_provider_registry") as mock_registry,
    ):
        mock_settings.return_value.knowledge_extraction_enabled = enabled
        mock_settings.return_value.entity_extraction_model_id = "test-model"
        _mock_ingestion_registry(mock_registry, embedding_vectors=[[0.1] * 1024])
        mock_registry.return_value.get_llm_provider.return_value = llm
        return await index_story_chunks(
            db=db,
            story_id=story.id,
            content="Story about Uncle Jim and Sarah in Chicago.",
            legacy_id=legacy.id,
            visibility=story.visibility,
            author_id=user.id,
            story_title="Remembering Sarah",
        )


async def _count(db: AsyncSession, model: type) -> int:
    return (await db.execute(select(func.count()).select_from(model))).scalar_one()


class TestKnowledgeExtraction:
    """Step 6 of indexing writes entities, claims and evidence."""

    @pytest.mark.asyncio
    async def test_extraction_writes_entities_claims_and_evidence(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        chunks = await _index(
            db_session, test_story, test_legacy, test_user, _llm_returning(_EXTRACTION)
        )
        assert chunks == 1

        nodes = {
            n.name: n for n in (await db_session.execute(select(KgNode))).scalars()
        }
        # Subject + Uncle Jim, Sarah, Chicago, Graduation, Pocket Watch.
        # "Vague Pal" is under the 0.7 confidence floor.
        assert set(nodes) == {
            test_legacy.name,
            "Uncle Jim",
            "Sarah",
            "Chicago",
            "Graduation",
            "Pocket Watch",
        }
        assert nodes["Chicago"].type == "place"
        assert nodes["Graduation"].type == "event"
        assert nodes["Pocket Watch"].type == "object"

        claims = list((await db_session.execute(select(KgClaim))).scalars())
        by_pred = {(c.subject_node_id, c.predicate): c for c in claims}
        # Five identity claims plus one relationship claim (Uncle Jim only).
        assert len(claims) == 6
        rel = by_pred[(nodes["Uncle Jim"].id, "family_of")]
        assert rel.object_node_id == nodes[test_legacy.name].id
        assert rel.qualifier == "uncle"
        assert rel.status == "proposed"
        assert rel.model_id == "test-model"
        assert rel.source_kind == "extraction"

        roles = {
            nid: by_pred[(nid, "is_a")]
            for nid in (nodes[n].id for n in ("Uncle Jim", "Sarah", "Chicago"))
        }
        evidence = {
            e.claim_id: e
            for e in (await db_session.execute(select(KgClaimEvidence))).scalars()
        }
        assert {e.story_id for e in evidence.values()} == {test_story.id}
        # Sarah is in the title and 0.95 confident -> about; Jim -> mentions.
        assert evidence[by_pred[(nodes["Sarah"].id, "is_a")].id].role == "about"
        assert evidence[by_pred[(nodes["Uncle Jim"].id, "is_a")].id].role == "mentions"
        assert evidence[roles[nodes["Chicago"].id].id].role == "set_at"
        assert (
            evidence[by_pred[(nodes["Graduation"].id, "is_a")].id].role == "references"
        )
        assert (
            evidence[by_pred[(nodes["Pocket Watch"].id, "is_a")].id].role
            == "references"
        )
        assert evidence[by_pred[(nodes["Sarah"].id, "is_a")].id].confidence == 0.95

        await db_session.refresh(test_story)
        assert test_story.knowledge_extracted_at is not None

    @pytest.mark.asyncio
    async def test_reindexing_is_idempotent(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        llm = _llm_returning(_EXTRACTION)
        await _index(db_session, test_story, test_legacy, test_user, llm)
        counts = [
            await _count(db_session, m) for m in (KgNode, KgClaim, KgClaimEvidence)
        ]

        await _index(db_session, test_story, test_legacy, test_user, llm)

        assert counts == [
            await _count(db_session, m) for m in (KgNode, KgClaim, KgClaimEvidence)
        ]

    @pytest.mark.asyncio
    async def test_records_knowledge_for_every_legacy_of_the_story(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_legacy_2: Legacy,
        test_story: Story,
    ) -> None:
        db_session.add(
            StoryLegacy(
                story_id=test_story.id,
                legacy_id=test_legacy_2.id,
                role="secondary",
                position=1,
            )
        )
        await db_session.commit()

        await _index(
            db_session, test_story, test_legacy, test_user, _llm_returning(_EXTRACTION)
        )

        legacy_ids: Sequence[object] = (
            (await db_session.execute(select(KgClaim.legacy_id).distinct()))
            .scalars()
            .all()
        )
        assert set(legacy_ids) == {test_legacy.id, test_legacy_2.id}
        # Same person, one entity per legacy.
        jims = (
            (await db_session.execute(select(KgNode).where(KgNode.name == "Uncle Jim")))
            .scalars()
            .all()
        )
        assert {n.legacy_id for n in jims} == {test_legacy.id, test_legacy_2.id}

    @pytest.mark.asyncio
    async def test_story_naming_nobody_is_stamped_and_clears_old_evidence(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        await _index(
            db_session, test_story, test_legacy, test_user, _llm_returning(_EXTRACTION)
        )
        empty = {k: [] for k in _EXTRACTION}

        await _index(
            db_session, test_story, test_legacy, test_user, _llm_returning(empty)
        )

        assert await _count(db_session, KgClaimEvidence) == 0
        assert await _count(db_session, KgClaim) == 0
        await db_session.refresh(test_story)
        assert test_story.knowledge_extracted_at is not None

    @pytest.mark.asyncio
    async def test_extractor_failure_keeps_indexing_and_writes_nothing(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        chunks = await _index(
            db_session, test_story, test_legacy, test_user, _failing_llm()
        )

        assert chunks == 1
        assert await count_chunks_for_story(db_session, test_story.id) == 1
        assert await _count(db_session, KgNode) == 0
        assert await _count(db_session, KgClaim) == 0
        assert await _count(db_session, KgClaimEvidence) == 0
        await db_session.refresh(test_story)
        assert test_story.knowledge_extracted_at is None

    @pytest.mark.asyncio
    async def test_extractor_failure_does_not_erase_earlier_knowledge(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        await _index(
            db_session, test_story, test_legacy, test_user, _llm_returning(_EXTRACTION)
        )
        before = [
            await _count(db_session, m) for m in (KgNode, KgClaim, KgClaimEvidence)
        ]

        await _index(db_session, test_story, test_legacy, test_user, _failing_llm())

        assert before == [
            await _count(db_session, m) for m in (KgNode, KgClaim, KgClaimEvidence)
        ]

    @pytest.mark.asyncio
    async def test_unparseable_extractor_output_writes_nothing(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        llm = AsyncMock()
        llm.stream_generate = Mock(side_effect=lambda **_: _async_iter(["not json"]))

        chunks = await _index(db_session, test_story, test_legacy, test_user, llm)

        assert chunks == 1
        assert await _count(db_session, KgClaim) == 0
        await db_session.refresh(test_story)
        assert test_story.knowledge_extracted_at is None

    @pytest.mark.asyncio
    async def test_flag_off_writes_nothing_and_skips_the_model(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        llm = _llm_returning(_EXTRACTION)

        chunks = await _index(
            db_session, test_story, test_legacy, test_user, llm, enabled=False
        )

        assert chunks == 1
        llm.stream_generate.assert_not_called()
        assert await _count(db_session, KgNode) == 0
        assert await _count(db_session, KgClaim) == 0
        assert await _count(db_session, KgClaimEvidence) == 0
        await db_session.refresh(test_story)
        assert test_story.knowledge_extracted_at is None

    @pytest.mark.asyncio
    async def test_graph_augmentation_flag_no_longer_gates_extraction(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        with (
            patch("app.services.ingestion.get_settings") as mock_settings,
            patch("app.services.ingestion.get_provider_registry") as mock_registry,
        ):
            mock_settings.return_value.graph_augmentation_enabled = False
            mock_settings.return_value.knowledge_extraction_enabled = True
            mock_settings.return_value.entity_extraction_model_id = "test-model"
            _mock_ingestion_registry(mock_registry, embedding_vectors=[[0.1] * 1024])
            mock_registry.return_value.get_llm_provider.return_value = _llm_returning(
                _EXTRACTION
            )
            await index_story_chunks(
                db=db_session,
                story_id=test_story.id,
                content="Story about Uncle Jim.",
                legacy_id=test_legacy.id,
                visibility=test_story.visibility,
                author_id=test_user.id,
            )
            # Ingestion never reaches for a graph adapter any more.
            mock_registry.return_value.get_graph_adapter.assert_not_called()

        assert await _count(db_session, KgClaim) > 0


async def _async_iter(chunks: list[str]):
    for chunk in chunks:
        yield chunk
