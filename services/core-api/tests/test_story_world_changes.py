"""World change log for story writes (world-api-foundation, task group 3).

The ``story_tripwire`` fixture fails any commit that changes a story's title,
visibility, status or legacies without noting a change for that legacy.
"""

from uuid import UUID, uuid4

import pytest
from fastapi import BackgroundTasks
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai import AIConversation
from app.models.associations import ConversationLegacy
from app.models.knowledge_graph import KgClaim, KgClaimEvidence, KgNode
from app.models.legacy import Legacy
from app.models.story import Story
from app.models.story_prompt import StoryPrompt
from app.models.user import User
from app.models.world import WorldChange
from app.schemas.associations import LegacyAssociationCreate
from app.schemas.story import StoryCreate, StoryUpdate
from app.services import ai as ai_service
from app.services import story as story_service
from app.services import story_prompts
from app.services.world_changes import NotedChange, note_story_fanout, noted_changes

pytestmark = pytest.mark.usefixtures("story_tripwire")


def _legacies(*legacies: Legacy) -> list[LegacyAssociationCreate]:
    return [
        LegacyAssociationCreate(
            legacy_id=leg.id, role="primary" if i == 0 else "secondary", position=i
        )
        for i, leg in enumerate(legacies)
    ]


async def _log(db: AsyncSession, legacy: Legacy) -> list[tuple[str, str, UUID | None]]:
    rows = await db.execute(
        select(WorldChange.kind, WorldChange.ref_type, WorldChange.ref_id)
        .where(WorldChange.legacy_id == legacy.id)
        .order_by(WorldChange.id)
    )
    return [(kind, ref_type, ref_id) for kind, ref_type, ref_id in rows.all()]


async def _seed_claim(
    db: AsyncSession, legacy: Legacy, story: Story
) -> tuple[KgClaim, KgNode, KgNode]:
    """A relationship claim between two entities, evidenced by *story*."""
    subject = KgNode(legacy_id=legacy.id, type="person", name="Rose", name_key="rose")
    other = KgNode(legacy_id=legacy.id, type="place", name="Chicago", name_key="chi")
    db.add_all([subject, other])
    await db.flush()
    claim = KgClaim(
        legacy_id=legacy.id,
        subject_node_id=subject.id,
        predicate="lived_in",
        object_node_id=other.id,
        source_kind="extraction",
        claim_key=f"k-{uuid4()}",
    )
    db.add(claim)
    await db.flush()
    db.add(KgClaimEvidence(claim_id=claim.id, story_id=story.id, role="about"))
    await db.commit()
    return claim, subject, other


class TestCreate:
    @pytest.mark.asyncio
    async def test_story_in_two_legacies_notes_one_change_in_each(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_legacy_2: Legacy,
    ) -> None:
        story = await story_service.create_story(
            db=db_session,
            user_id=test_user.id,
            data=StoryCreate(
                title="Both",
                content="Body",
                visibility="private",
                legacies=_legacies(test_legacy, test_legacy_2),
            ),
        )
        expected = [("story.created", "story", story.id)]
        assert await _log(db_session, test_legacy) == expected
        assert await _log(db_session, test_legacy_2) == expected

    @pytest.mark.asyncio
    async def test_act_write_story_notes_story_created(
        self, db_session: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        prompt = StoryPrompt(
            user_id=test_user.id,
            legacy_id=test_legacy.id,
            prompt_text="Tell me about Rose",
            category="memory",
        )
        db_session.add(prompt)
        await db_session.commit()

        result = await story_prompts.act_on_prompt(
            db_session, prompt.id, "write_story", test_user.id
        )
        assert noted_changes(db_session) == [
            NotedChange(
                test_legacy.id, "story.created", "story", UUID(str(result["story_id"]))
            )
        ]
        await db_session.commit()
        assert len(await _log(db_session, test_legacy)) == 1

    @pytest.mark.asyncio
    async def test_evolve_conversation_notes_story_created(
        self, db_session: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        conversation = AIConversation(user_id=test_user.id, persona_id="biographer")
        db_session.add(conversation)
        await db_session.flush()
        db_session.add(
            ConversationLegacy(
                conversation_id=conversation.id,
                legacy_id=test_legacy.id,
                role="primary",
                position=0,
            )
        )
        await db_session.commit()

        result = await ai_service.evolve_conversation(
            db_session, conversation.id, test_user.id
        )
        assert noted_changes(db_session) == [
            NotedChange(test_legacy.id, "story.created", "story", UUID(result.story_id))
        ]
        await db_session.commit()
        assert len(await _log(db_session, test_legacy)) == 1


class TestUpdate:
    @pytest.mark.asyncio
    async def test_content_only_save_notes_nothing(
        self, db_session: AsyncSession, test_user: User, test_story: Story
    ) -> None:
        await story_service.update_story(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story.id,
            data=StoryUpdate(content="Different words entirely"),
            background_tasks=BackgroundTasks(),
        )
        assert noted_changes(db_session) == []

    @pytest.mark.asyncio
    async def test_resending_same_legacies_with_content_notes_nothing(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        """Autosave sends the legacies list every time; unchanged means no note."""
        await story_service.update_story(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story.id,
            data=StoryUpdate(content="More words", legacies=_legacies(test_legacy)),
            background_tasks=BackgroundTasks(),
        )
        assert await _log(db_session, test_legacy) == []

    @pytest.mark.asyncio
    async def test_title_change_notes_story_updated(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        await story_service.update_story(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story.id,
            data=StoryUpdate(title="A new title"),
            background_tasks=BackgroundTasks(),
        )
        assert await _log(db_session, test_legacy) == [
            ("story.updated", "story", test_story.id)
        ]

    @pytest.mark.asyncio
    async def test_association_change_notes_removed_and_added_legacies(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_legacy_2: Legacy,
        test_story: Story,
    ) -> None:
        await story_service.update_story(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story.id,
            data=StoryUpdate(legacies=_legacies(test_legacy_2)),
            background_tasks=BackgroundTasks(),
        )
        expected = [("story.updated", "story", test_story.id)]
        assert await _log(db_session, test_legacy) == expected
        assert await _log(db_session, test_legacy_2) == expected

    @pytest.mark.asyncio
    async def test_visibility_change_notes_the_claims_the_story_evidences(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story_personal: Story,
    ) -> None:
        claim, subject, obj = await _seed_claim(
            db_session, test_legacy, test_story_personal
        )
        await story_service.update_story(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story_personal.id,
            data=StoryUpdate(visibility="private"),
            background_tasks=BackgroundTasks(),
        )
        assert sorted(await _log(db_session, test_legacy), key=str) == sorted(
            [
                ("story.updated", "story", test_story_personal.id),
                ("claim.updated", "claim", claim.id),
                ("node.updated", "node", subject.id),
                ("node.updated", "node", obj.id),
            ],
            key=str,
        )


class TestDelete:
    @pytest.mark.asyncio
    async def test_delete_notes_story_removed_and_the_fanout(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        story_id = test_story.id
        claim, subject, obj = await _seed_claim(db_session, test_legacy, test_story)
        await story_service.delete_story(
            db=db_session, user_id=test_user.id, story_id=story_id
        )
        logged = await _log(db_session, test_legacy)
        assert ("story.removed", "story", story_id) in logged
        assert ("claim.updated", "claim", claim.id) in logged
        assert ("node.updated", "node", subject.id) in logged
        assert ("node.updated", "node", obj.id) in logged


class TestFanoutHelper:
    @pytest.mark.asyncio
    async def test_only_claims_in_the_named_legacies_are_noted(
        self,
        db_session: AsyncSession,
        test_legacy: Legacy,
        test_legacy_2: Legacy,
        test_story: Story,
    ) -> None:
        claim, _, _ = await _seed_claim(db_session, test_legacy, test_story)
        await note_story_fanout(
            db_session, test_story.id, [test_legacy_2.id], "story.updated"
        )
        noted = noted_changes(db_session)
        assert [(c.legacy_id, c.kind) for c in noted] == [
            (test_legacy_2.id, "story.updated")
        ]
        await note_story_fanout(
            db_session, test_story.id, [test_legacy.id], "story.updated"
        )
        kinds = {
            c.kind for c in noted_changes(db_session) if c.legacy_id == test_legacy.id
        }
        assert kinds == {"story.updated", "claim.updated", "node.updated"}
        assert claim.id in {c.ref_id for c in noted_changes(db_session)}
