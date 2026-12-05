"""Rules and ranking over real views: visibility follows the caller's view."""

from __future__ import annotations

from datetime import date
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.knowledge_graph import KgClaim, KgNode
from app.models.legacy import Legacy, LegacyMember
from app.models.user import User
from app.schemas.world import WorldView
from app.services import knowledge as k
from app.services.knowledge import EntityMention, StoryKnowledge
from app.services.knowledge_read import KnowledgeAccess
from app.services.questions.rank import order_questions
from app.services.questions.rules import GapCandidate, gap_candidates
from app.services.world_snapshot import compute_world_view
from tests.kg_support import make_story

pytestmark = pytest.mark.asyncio


async def _remember(
    db: AsyncSession,
    story_id: UUID,
    legacy: Legacy,
    *mentions: EntityMention,
) -> None:
    await k.replace_story_knowledge(
        db,
        story_id=story_id,
        legacy_id=legacy.id,
        knowledge=StoryKnowledge(entities=mentions, model_id="test-model"),
    )


def _residence(name: str) -> EntityMention:
    return EntityMention(
        "place",
        name,
        role="set_at",
        confidence=0.9,
        attrs={"place_type": "residence"},
    )


async def _access(
    db: AsyncSession, legacy: Legacy, user: User, role: str
) -> KnowledgeAccess:
    existing = (
        await db.execute(
            select(LegacyMember).where(
                LegacyMember.legacy_id == legacy.id, LegacyMember.user_id == user.id
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        db.add(LegacyMember(legacy_id=legacy.id, user_id=user.id, role=role))
        await db.commit()
    return KnowledgeAccess(
        user_id=user.id,
        legacy_id=legacy.id,
        role=role,
        can_review=role in ("creator", "admin", "advocate"),
    )


async def _candidates(
    db: AsyncSession, access: KnowledgeAccess
) -> tuple[WorldView, list[GapCandidate]]:
    view = await compute_world_view(db, access)
    ids = [n.id for n in view.nodes if n.type in ("place", "object")]
    attrs = {
        node_id: attrs
        for node_id, attrs in (
            await db.execute(select(KgNode.id, KgNode.attrs).where(KgNode.id.in_(ids)))
        ).all()
    }
    return view, gap_candidates(view, attrs)


def _rules(candidates: list[GapCandidate]) -> list[str]:
    return [c.rule for c in candidates]


class TestVisibility:
    async def test_residence_in_another_members_personal_story_is_invisible(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
    ) -> None:
        personal = await make_story(
            db_session, test_user, test_legacy, "Private", "personal"
        )
        await _remember(db_session, personal.id, test_legacy, _residence("Maple House"))

        member = await _access(db_session, test_legacy, test_user_2, "advocate")
        view, candidates = await _candidates(db_session, member)
        assert "no_home" in _rules(candidates)
        assert "home_thin" not in _rules(candidates)
        questions = order_questions(
            legacy_id=test_legacy.id,
            legacy_name=test_legacy.name,
            user_id=test_user_2.id,
            on=date(2026, 12, 5),
            candidates=candidates,
        )
        assert all("Maple House" not in q.text for q in questions)
        assert all(q.gap is None or q.gap.node_id is None for q in questions), (
            "no gap names a node the caller cannot see"
        )

        # The author sees their own personal story, so the home is thin for them.
        owner = await _access(db_session, test_legacy, test_user, "creator")
        _, owner_candidates = await _candidates(db_session, owner)
        assert "no_home" not in _rules(owner_candidates)
        assert "home_thin" in _rules(owner_candidates)

    async def test_disputed_object_yields_no_object_untold(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
    ) -> None:
        story = await make_story(db_session, test_user, test_legacy, "The clock")
        await _remember(
            db_session,
            story.id,
            test_legacy,
            EntityMention("object", "Grandfather clock", role="references"),
        )
        member = await _access(db_session, test_legacy, test_user_2, "advocate")
        _, before = await _candidates(db_session, member)
        assert "object_untold" in _rules(before)

        node = (
            await db_session.execute(
                select(KgNode).where(KgNode.name == "Grandfather clock")
            )
        ).scalar_one()
        identity = (
            await db_session.execute(
                select(KgClaim).where(
                    KgClaim.subject_node_id == node.id, KgClaim.predicate == "is_a"
                )
            )
        ).scalar_one()
        await k.dispute_claim(db_session, identity.id, test_user_2.id)

        _, after = await _candidates(db_session, member)
        assert "object_untold" not in _rules(after)
        assert "no_objects" in _rules(after)

    async def test_suggested_residence_with_one_story_is_thin_for_a_reviewer(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_user_3: User,
        test_legacy: Legacy,
    ) -> None:
        story = await make_story(db_session, test_user, test_legacy, "Maple days")
        await _remember(db_session, story.id, test_legacy, _residence("Maple House"))

        reviewer = await _access(db_session, test_legacy, test_user_2, "advocate")
        _, candidates = await _candidates(db_session, reviewer)
        [thin] = [c for c in candidates if c.rule == "home_thin"]
        assert thin.entity == "Maple House"
        assert "no_home" not in _rules(candidates)

        # A reader below advocate sees only confirmed claims: nothing suggested.
        admirer = await _access(db_session, test_legacy, test_user_3, "admirer")
        _, admirer_candidates = await _candidates(db_session, admirer)
        assert "home_thin" not in _rules(admirer_candidates)
        assert "no_home" in _rules(admirer_candidates)
