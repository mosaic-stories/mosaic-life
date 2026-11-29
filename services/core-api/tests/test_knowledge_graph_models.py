"""Database tests for the knowledge layer tables (claims, evidence, votes)."""

from collections.abc import AsyncGenerator

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.knowledge_graph import KgClaim, KgClaimEvidence, KgClaimVote, KgNode
from app.models.legacy import Legacy
from app.models.story import Story
from app.models.user import User


@pytest_asyncio.fixture
async def fk_db(db_session: AsyncSession) -> AsyncGenerator[AsyncSession, None]:
    """`db_session` with SQLite foreign-key enforcement (and so cascades) on.

    Same approach as tests/integration/test_response_to_story_flow.py: the
    pragma is per-connection and is turned off again so teardown's
    ``drop_all`` is not tripped by the pre-existing circular FKs.
    """
    await db_session.execute(text("PRAGMA foreign_keys=ON"))
    try:
        yield db_session
    finally:
        await db_session.rollback()
        await db_session.execute(text("PRAGMA foreign_keys=OFF"))


def _node(legacy: Legacy, name: str, key: str | None = None) -> KgNode:
    return KgNode(
        legacy_id=legacy.id, type="person", name=name, name_key=key or name.lower()
    )


def _claim(
    legacy: Legacy, node: KgNode, key: str = "k1", status: str = "proposed"
) -> KgClaim:
    return KgClaim(
        legacy_id=legacy.id,
        subject_node_id=node.id,
        predicate="is_a",
        source_kind="extraction",
        status=status,
        claim_key=key,
    )


async def _count(db: AsyncSession, model: type) -> int:
    return (await db.execute(select(func.count()).select_from(model))).scalar_one()


class TestKgNode:
    @pytest.mark.asyncio
    async def test_duplicate_name_key_in_one_legacy_rejected(
        self, fk_db: AsyncSession, test_legacy: Legacy
    ) -> None:
        fk_db.add(_node(test_legacy, "Aunt Rose", "aunt rose"))
        await fk_db.flush()

        fk_db.add(_node(test_legacy, "aunt  rose", "aunt rose"))
        with pytest.raises(IntegrityError):
            await fk_db.flush()

    @pytest.mark.asyncio
    async def test_same_name_key_allowed_in_other_legacy_or_type(
        self, fk_db: AsyncSession, test_legacy: Legacy, test_legacy_2: Legacy
    ) -> None:
        fk_db.add(_node(test_legacy, "Rose", "rose"))
        fk_db.add(_node(test_legacy_2, "Rose", "rose"))
        fk_db.add(
            KgNode(legacy_id=test_legacy.id, type="place", name="Rose", name_key="rose")
        )
        await fk_db.flush()
        assert await _count(fk_db, KgNode) == 3

    @pytest.mark.asyncio
    async def test_merged_node_does_not_block_name_key(
        self, fk_db: AsyncSession, test_legacy: Legacy
    ) -> None:
        keeper = _node(test_legacy, "Rose", "rose")
        fk_db.add(keeper)
        await fk_db.flush()

        merged = _node(test_legacy, "Rosie", "rose")
        merged.merged_into_id = keeper.id
        fk_db.add(merged)
        await fk_db.flush()
        assert await _count(fk_db, KgNode) == 2

    @pytest.mark.asyncio
    async def test_invalid_type_rejected(
        self, fk_db: AsyncSession, test_legacy: Legacy
    ) -> None:
        fk_db.add(
            KgNode(legacy_id=test_legacy.id, type="animal", name="Rex", name_key="rex")
        )
        with pytest.raises(IntegrityError):
            await fk_db.flush()


class TestKgClaim:
    @pytest.mark.asyncio
    async def test_invalid_status_rejected(
        self, fk_db: AsyncSession, test_legacy: Legacy
    ) -> None:
        node = _node(test_legacy, "Rose")
        fk_db.add(node)
        await fk_db.flush()

        fk_db.add(_claim(test_legacy, node, status="rejected"))
        with pytest.raises(IntegrityError):
            await fk_db.flush()

    @pytest.mark.asyncio
    async def test_invalid_source_kind_rejected(
        self, fk_db: AsyncSession, test_legacy: Legacy
    ) -> None:
        node = _node(test_legacy, "Rose")
        fk_db.add(node)
        await fk_db.flush()

        claim = _claim(test_legacy, node)
        claim.source_kind = "guess"
        fk_db.add(claim)
        with pytest.raises(IntegrityError):
            await fk_db.flush()

    @pytest.mark.asyncio
    async def test_duplicate_claim_key_in_one_legacy_rejected(
        self, fk_db: AsyncSession, test_legacy: Legacy
    ) -> None:
        node = _node(test_legacy, "Rose")
        fk_db.add(node)
        await fk_db.flush()
        fk_db.add(_claim(test_legacy, node, key="same"))
        await fk_db.flush()

        fk_db.add(_claim(test_legacy, node, key="same"))
        with pytest.raises(IntegrityError):
            await fk_db.flush()


class TestKgClaimEvidence:
    @pytest.mark.asyncio
    async def test_invalid_role_rejected(
        self, fk_db: AsyncSession, test_legacy: Legacy, test_story: Story
    ) -> None:
        node = _node(test_legacy, "Rose")
        fk_db.add(node)
        await fk_db.flush()
        claim = _claim(test_legacy, node)
        fk_db.add(claim)
        await fk_db.flush()

        fk_db.add(KgClaimEvidence(claim_id=claim.id, story_id=test_story.id, role="x"))
        with pytest.raises(IntegrityError):
            await fk_db.flush()

    @pytest.mark.asyncio
    async def test_second_evidence_row_for_same_story_rejected(
        self, fk_db: AsyncSession, test_legacy: Legacy, test_story: Story
    ) -> None:
        node = _node(test_legacy, "Rose")
        fk_db.add(node)
        await fk_db.flush()
        claim = _claim(test_legacy, node)
        fk_db.add(claim)
        await fk_db.flush()
        fk_db.add(
            KgClaimEvidence(claim_id=claim.id, story_id=test_story.id, role="about")
        )
        await fk_db.flush()

        fk_db.add(
            KgClaimEvidence(claim_id=claim.id, story_id=test_story.id, role="mentions")
        )
        with pytest.raises(IntegrityError):
            await fk_db.flush()


class TestKgClaimVote:
    @pytest.mark.asyncio
    async def test_second_mark_by_same_member_rejected(
        self, fk_db: AsyncSession, test_legacy: Legacy, test_user: User
    ) -> None:
        node = _node(test_legacy, "Rose")
        fk_db.add(node)
        await fk_db.flush()
        claim = _claim(test_legacy, node)
        fk_db.add(claim)
        await fk_db.flush()
        fk_db.add(KgClaimVote(claim_id=claim.id, user_id=test_user.id, vote="confirm"))
        await fk_db.flush()
        fk_db.expunge_all()

        fk_db.add(KgClaimVote(claim_id=claim.id, user_id=test_user.id, vote="dispute"))
        with pytest.raises(IntegrityError):
            await fk_db.flush()

    @pytest.mark.asyncio
    async def test_invalid_vote_rejected(
        self, fk_db: AsyncSession, test_legacy: Legacy, test_user: User
    ) -> None:
        node = _node(test_legacy, "Rose")
        fk_db.add(node)
        await fk_db.flush()
        claim = _claim(test_legacy, node)
        fk_db.add(claim)
        await fk_db.flush()

        fk_db.add(KgClaimVote(claim_id=claim.id, user_id=test_user.id, vote="maybe"))
        with pytest.raises(IntegrityError):
            await fk_db.flush()


class TestCascades:
    @pytest.mark.asyncio
    async def test_deleting_legacy_removes_dependent_rows(
        self,
        fk_db: AsyncSession,
        test_legacy: Legacy,
        test_story: Story,
        test_user: User,
    ) -> None:
        node = _node(test_legacy, "Rose")
        fk_db.add(node)
        await fk_db.flush()
        claim = _claim(test_legacy, node)
        fk_db.add(claim)
        await fk_db.flush()
        fk_db.add(
            KgClaimEvidence(claim_id=claim.id, story_id=test_story.id, role="about")
        )
        fk_db.add(KgClaimVote(claim_id=claim.id, user_id=test_user.id, vote="confirm"))
        await fk_db.flush()

        await fk_db.execute(delete(Legacy).where(Legacy.id == test_legacy.id))

        for model in (KgNode, KgClaim, KgClaimEvidence, KgClaimVote):
            assert await _count(fk_db, model) == 0, model.__name__

    @pytest.mark.asyncio
    async def test_deleting_story_removes_only_its_evidence(
        self,
        fk_db: AsyncSession,
        test_legacy: Legacy,
        test_story: Story,
        test_story_public: Story,
    ) -> None:
        node = _node(test_legacy, "Rose")
        fk_db.add(node)
        await fk_db.flush()
        claim = _claim(test_legacy, node)
        fk_db.add(claim)
        await fk_db.flush()
        fk_db.add(
            KgClaimEvidence(claim_id=claim.id, story_id=test_story.id, role="about")
        )
        fk_db.add(
            KgClaimEvidence(
                claim_id=claim.id, story_id=test_story_public.id, role="mentions"
            )
        )
        await fk_db.flush()

        await fk_db.execute(delete(Story).where(Story.id == test_story.id))

        remaining = (await fk_db.execute(select(KgClaimEvidence))).scalars().all()
        assert [e.story_id for e in remaining] == [test_story_public.id]
        # Claim and entity stay; orphan handling is the service's job.
        assert await _count(fk_db, KgClaim) == 1
        assert await _count(fk_db, KgNode) == 1

    @pytest.mark.asyncio
    async def test_deleting_user_removes_votes_and_clears_provenance(
        self,
        fk_db: AsyncSession,
        test_legacy: Legacy,
        test_user_2: User,
    ) -> None:
        node = _node(test_legacy, "Rose")
        fk_db.add(node)
        await fk_db.flush()
        claim = _claim(test_legacy, node)
        claim.source_kind = "member"
        claim.asserted_by_user_id = test_user_2.id
        fk_db.add(claim)
        await fk_db.flush()
        fk_db.add(
            KgClaimVote(claim_id=claim.id, user_id=test_user_2.id, vote="confirm")
        )
        await fk_db.flush()

        await fk_db.execute(delete(User).where(User.id == test_user_2.id))

        assert await _count(fk_db, KgClaimVote) == 0
        stored = (await fk_db.execute(select(KgClaim.asserted_by_user_id))).scalar_one()
        assert stored is None
