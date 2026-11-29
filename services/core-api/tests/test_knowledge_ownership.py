"""Ownership of knowledge: data export, account deletion and legacy deletion."""

from collections.abc import AsyncGenerator
from typing import Any
from uuid import UUID

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.knowledge_graph import KgClaim, KgClaimEvidence, KgClaimVote, KgNode
from app.models.legacy import Legacy
from app.models.story import Story
from app.models.user import User
from app.models.world import WorldChange
from app.schemas.account import DeleteAccountRequest
from app.services import knowledge as k
from app.services import legacy as legacy_service
from app.services import settings as settings_service
from app.services.knowledge import EntityMention, RelationshipMention, StoryKnowledge
from app.services.world_changes import note_change

pytestmark = pytest.mark.usefixtures("knowledge_tripwire")


def _rose() -> StoryKnowledge:
    return StoryKnowledge(
        entities=[
            EntityMention(
                type="person",
                name="Aunt Rose",
                role="about",
                confidence=0.9,
                relationship=RelationshipMention("family_of", "mother's sister"),
            ),
            EntityMention(
                type="place", name="Springfield", role="set_at", confidence=0.8
            ),
        ],
        model_id="test-model",
    )


async def _seed(db: AsyncSession, story: Story, legacy: Legacy) -> None:
    await k.replace_story_knowledge(
        db, story_id=story.id, legacy_id=legacy.id, knowledge=_rose()
    )


async def _claim(db: AsyncSession, predicate: str) -> KgClaim:
    """The claim with this predicate whose subject is Aunt Rose."""
    return (
        await db.execute(
            select(KgClaim)
            .join(KgNode, KgNode.id == KgClaim.subject_node_id)
            .where(KgClaim.predicate == predicate, KgNode.name == "Aunt Rose")
        )
    ).scalar_one()


async def _count(db: AsyncSession, model: type) -> int:
    return (await db.execute(select(func.count()).select_from(model))).scalar_one()


@pytest_asyncio.fixture
async def enforce_foreign_keys(
    db_session: AsyncSession,
) -> AsyncGenerator[None, None]:
    """Make SQLite honour ON DELETE CASCADE / SET NULL, as PostgreSQL does."""
    if db_session.bind.dialect.name != "sqlite":
        yield
        return
    await db_session.commit()
    await db_session.execute(text("PRAGMA foreign_keys=ON"))
    yield
    await db_session.rollback()
    await db_session.execute(text("PRAGMA foreign_keys=OFF"))


async def _log_after(db: AsyncSession, mark: int) -> list[tuple[str, UUID | None]]:
    rows = await db.execute(
        select(WorldChange.kind, WorldChange.ref_id)
        .where(WorldChange.id > mark)
        .order_by(WorldChange.id)
    )
    return [(kind, ref_id) for kind, ref_id in rows.all()]


async def _log_mark(db: AsyncSession) -> int:
    return (
        await db.execute(select(func.coalesce(func.max(WorldChange.id), 0)))
    ).scalar_one()


async def _export(db: AsyncSession, user_id: UUID) -> dict[str, Any]:
    token, _ = settings_service._create_export_token(user_id)
    return await settings_service.get_user_data_export(db, user_id, token)


async def _delete_account(db: AsyncSession, user_id: UUID) -> None:
    token, _ = settings_service.create_account_deletion_token(user_id)
    await settings_service.delete_user_account(
        db,
        user_id,
        DeleteAccountRequest(confirmation_token=token, confirmation_text="DELETE"),
    )


class TestDataExport:
    @pytest.mark.asyncio
    async def test_export_includes_claims_from_users_stories_and_their_marks(
        self,
        db_session: AsyncSession,
        test_legacy: Legacy,
        test_story: Story,
        test_user: User,
        test_user_2: User,
    ) -> None:
        await _seed(db_session, test_story, test_legacy)
        identity = await _claim(db_session, "is_a")
        family = await _claim(db_session, "family_of")
        await k.confirm_claim(db_session, identity.id, test_user.id)
        await k.dispute_claim(db_session, family.id, test_user.id)
        await k.confirm_claim(db_session, family.id, test_user_2.id)

        export = await _export(db_session, test_user.id)

        knowledge = export["knowledge"]
        claims = {
            (c["subject"]["name"], c["predicate"]): c for c in knowledge["claims"]
        }
        assert set(claims) == {
            ("Aunt Rose", "is_a"),
            ("Aunt Rose", "family_of"),
            ("Springfield", "is_a"),
        }
        rose = claims[("Aunt Rose", "family_of")]
        assert rose["object"] == {"name": "Test Legacy", "type": "person"}
        assert rose["qualifier"] == "mother's sister"
        assert rose["status"] == "disputed"
        assert rose["provenance"]["source_kind"] == "extraction"
        assert rose["provenance"]["model_id"] == "test-model"
        assert rose["provenance"]["confidence"] == 0.9
        assert rose["provenance"]["asserted_by_you"] is False
        assert rose["legacy_id"] == str(test_legacy.id)
        assert rose["evidence"] == [
            {"story_id": str(test_story.id), "role": "mentions"}
        ]
        assert claims[("Aunt Rose", "is_a")]["status"] == "confirmed"
        assert claims[("Springfield", "is_a")]["status"] == "proposed"

        marks = {m["claim_id"]: m for m in knowledge["marks"]}
        assert set(marks) == {str(identity.id), str(family.id)}
        assert marks[str(identity.id)]["vote"] == "confirm"
        assert marks[str(family.id)]["vote"] == "dispute"
        assert marks[str(family.id)]["subject"] == "Aunt Rose"
        assert marks[str(family.id)]["object"] == "Test Legacy"
        # Another member's mark is not in this user's export.
        assert len(knowledge["marks"]) == 2

    @pytest.mark.asyncio
    async def test_export_without_knowledge_has_empty_section(
        self, db_session: AsyncSession, test_user: User
    ) -> None:
        export = await _export(db_session, test_user.id)

        assert export["knowledge"] == {"claims": [], "marks": []}

    @pytest.mark.asyncio
    async def test_export_omits_claims_evidenced_only_by_other_authors(
        self,
        db_session: AsyncSession,
        test_legacy: Legacy,
        test_story: Story,
        test_user_2: User,
    ) -> None:
        await _seed(db_session, test_story, test_legacy)
        # test_user_2 wrote no stories and holds no marks.

        export = await _export(db_session, test_user_2.id)

        assert export["knowledge"] == {"claims": [], "marks": []}


class TestAccountDeletion:
    @pytest.mark.asyncio
    async def test_authored_story_cleanup_preserves_other_members_marks(
        self,
        enforce_foreign_keys: None,
        db_session: AsyncSession,
        test_legacy: Legacy,
        test_story: Story,
        test_user: User,
        test_user_2: User,
    ) -> None:
        # Keep the legacy alive while deleting its story's author.
        test_story.author_id = test_user_2.id
        await db_session.commit()
        await _seed(db_session, test_story, test_legacy)
        family = await _claim(db_session, "family_of")
        family_id = family.id
        identity = await _claim(db_session, "is_a")
        await k.confirm_claim(db_session, identity.id, test_user_2.id)
        await k.dispute_claim(db_session, family_id, test_user.id)

        await _delete_account(db_session, test_user_2.id)

        claims = (await db_session.execute(select(KgClaim))).scalars().all()
        assert [(c.id, c.status) for c in claims] == [(family_id, "disputed")]
        assert await _count(db_session, KgClaimEvidence) == 0
        assert await _count(db_session, KgClaimVote) == 1
        nodes = (await db_session.execute(select(KgNode))).scalars().all()
        assert {n.name for n in nodes} == {"Aunt Rose", test_legacy.name}

    @pytest.mark.asyncio
    async def test_deleting_only_confirmer_returns_claim_to_proposed(
        self,
        enforce_foreign_keys: None,
        db_session: AsyncSession,
        test_legacy: Legacy,
        test_story: Story,
        test_user: User,
        test_user_2: User,
    ) -> None:
        await _seed(db_session, test_story, test_legacy)
        claim_id = (await _claim(db_session, "family_of")).id
        await k.confirm_claim(db_session, claim_id, test_user_2.id)
        assert (await _claim(db_session, "family_of")).status == "confirmed"
        deleted_id = test_user_2.id
        mark = await _log_mark(db_session)

        await _delete_account(db_session, deleted_id)

        # The claim whose mark went away is noted, named for its new status.
        assert await _log_after(db_session, mark) == [("claim.updated", claim_id)]

        claim = (
            await db_session.execute(
                select(KgClaim)
                .where(KgClaim.id == claim_id)
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        assert claim.status == "proposed"
        assert await _count(db_session, KgClaimVote) == 0

    @pytest.mark.asyncio
    async def test_remaining_marks_decide_status_after_deletion(
        self,
        enforce_foreign_keys: None,
        db_session: AsyncSession,
        test_legacy: Legacy,
        test_story: Story,
        test_user: User,
        test_user_2: User,
    ) -> None:
        await _seed(db_session, test_story, test_legacy)
        claim_id = (await _claim(db_session, "family_of")).id
        await k.confirm_claim(db_session, claim_id, test_user.id)
        await k.dispute_claim(db_session, claim_id, test_user_2.id)
        assert (await _claim(db_session, "family_of")).status == "disputed"
        mark = await _log_mark(db_session)

        await _delete_account(db_session, test_user_2.id)

        assert await _log_after(db_session, mark) == [("claim.confirmed", claim_id)]

        claim = (
            await db_session.execute(
                select(KgClaim)
                .where(KgClaim.id == claim_id)
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        assert claim.status == "confirmed"
        votes = (await db_session.execute(select(KgClaimVote))).scalars().all()
        assert [(v.user_id, v.vote) for v in votes] == [(test_user.id, "confirm")]

    @pytest.mark.asyncio
    async def test_deletion_clears_provenance_but_keeps_claim(
        self,
        enforce_foreign_keys: None,
        db_session: AsyncSession,
        test_legacy: Legacy,
        test_story: Story,
        test_user: User,
        test_user_2: User,
    ) -> None:
        await _seed(db_session, test_story, test_legacy)
        claim = await _claim(db_session, "family_of")
        claim.asserted_by_user_id = test_user_2.id
        claim_id = claim.id
        note_change(db_session, test_legacy.id, "claim.updated", "claim", claim_id)
        await db_session.commit()
        mark = await _log_mark(db_session)

        await _delete_account(db_session, test_user_2.id)

        # The asserting user is part of the claim's source, so the claim changed.
        assert await _log_after(db_session, mark) == [("claim.updated", claim_id)]

        kept = (
            await db_session.execute(
                select(KgClaim)
                .where(KgClaim.id == claim_id)
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        assert kept.asserted_by_user_id is None


class TestLegacyDeletion:
    @pytest.mark.asyncio
    async def test_deleting_a_legacy_leaves_no_knowledge_rows(
        self,
        enforce_foreign_keys: None,
        db_session: AsyncSession,
        test_legacy: Legacy,
        test_legacy_2: Legacy,
        test_story: Story,
        test_user: User,
        test_user_2: User,
    ) -> None:
        await _seed(db_session, test_story, test_legacy)
        # Knowledge in another legacy must survive.
        await k.replace_story_knowledge(
            db_session,
            story_id=test_story.id,
            legacy_id=test_legacy_2.id,
            knowledge=_rose(),
        )
        claim = await _claim_in(db_session, test_legacy.id, "family_of")
        await k.confirm_claim(db_session, claim.id, test_user_2.id)
        legacy_id = test_legacy.id
        other_id = test_legacy_2.id
        assert await _count(db_session, KgNode) > 0

        await legacy_service.delete_legacy(db_session, test_user.id, legacy_id)

        for model in (KgNode, KgClaim):
            gone = (
                await db_session.execute(
                    select(func.count())
                    .select_from(model)
                    .where(model.legacy_id == legacy_id)
                )
            ).scalar_one()
            assert gone == 0, model.__name__
        remaining_claims = (
            (
                await db_session.execute(
                    select(KgClaim.id).where(KgClaim.legacy_id == legacy_id)
                )
            )
            .scalars()
            .all()
        )
        assert remaining_claims == []
        # No evidence or mark points at a claim of the deleted legacy.
        assert await _count(db_session, KgClaimEvidence) == (
            await _evidence_count_for_legacy(db_session, other_id)
        )
        assert await _count(db_session, KgClaimVote) == 0
        # The other legacy is untouched.
        assert (
            await db_session.execute(
                select(func.count())
                .select_from(KgNode)
                .where(KgNode.legacy_id == other_id)
            )
        ).scalar_one() == 3  # subject, Aunt Rose, Springfield


async def _claim_in(db: AsyncSession, legacy_id: UUID, predicate: str) -> KgClaim:
    return (
        await db.execute(
            select(KgClaim).where(
                KgClaim.legacy_id == legacy_id, KgClaim.predicate == predicate
            )
        )
    ).scalar_one()


async def _evidence_count_for_legacy(db: AsyncSession, legacy_id: UUID) -> int:
    return (
        await db.execute(
            select(func.count())
            .select_from(KgClaimEvidence)
            .join(KgClaim, KgClaim.id == KgClaimEvidence.claim_id)
            .where(KgClaim.legacy_id == legacy_id)
        )
    ).scalar_one()
