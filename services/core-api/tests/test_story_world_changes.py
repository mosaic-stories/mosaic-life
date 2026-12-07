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
from app.models.associations import ConversationLegacy, StoryLegacy
from app.models.knowledge_graph import KgClaim, KgClaimEvidence, KgNode
from app.models.legacy import Legacy
from app.models.person import Person
from app.models.story import Story
from app.models.user import User
from app.models.world import WorldChange
from app.schemas.associations import LegacyAssociationCreate
from app.schemas.story import StoryCreate, StoryUpdate
from app.schemas.teller import NewTellerChoice, SubjectTellerChoice, TellerChoice
from app.services import ai as ai_service
from app.services import story as story_service
from app.services.world_changes import NotedChange, note_story_fanout, noted_changes
from tests.world_tripwire import WorldChangeNotNoted, WorldTripwire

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


class TestTeller:
    """Setting, changing or clearing a teller is a snapshot change (story-told-by
    D9): ``teller_person_id`` is a tracked Story column."""

    @staticmethod
    async def _hold_story_legacies(db: AsyncSession) -> list[StoryLegacy]:
        """Load StoryLegacy rows, as story writes do, so the wire can see them.

        The identity map is weak: the caller must keep the returned rows.
        """
        held = list((await db.execute(select(StoryLegacy))).scalars().all())
        assert held
        return held

    @pytest.mark.asyncio
    async def test_unnoted_teller_change_fails(
        self,
        db_session: AsyncSession,
        story_tripwire: WorldTripwire,
        test_story: Story,
        test_person: Person,
    ) -> None:
        held = await self._hold_story_legacies(db_session)
        test_story.teller_person_id = test_person.id
        with pytest.raises(WorldChangeNotNoted):
            await db_session.commit()
        assert held  # the rows stayed in the session through the commit

        story_tripwire.violations.clear()
        await db_session.rollback()

    @pytest.mark.asyncio
    async def test_unnoted_teller_clear_fails(
        self,
        db_session: AsyncSession,
        story_tripwire: WorldTripwire,
        test_story: Story,
        test_person: Person,
    ) -> None:
        with story_tripwire.paused():
            test_story.teller_person_id = test_person.id
            await db_session.commit()
        held = await self._hold_story_legacies(db_session)

        test_story.teller_person_id = None
        with pytest.raises(WorldChangeNotNoted):
            await db_session.commit()
        assert held

        story_tripwire.violations.clear()
        await db_session.rollback()

    @pytest.mark.asyncio
    async def test_confirmation_is_not_tracked(
        self,
        db_session: AsyncSession,
        story_tripwire: WorldTripwire,
        test_user: User,
        test_story: Story,
        test_person: Person,
    ) -> None:
        """The snapshot carries the teller's id, not the author's confirmation."""
        with story_tripwire.paused():
            test_story.teller_person_id = test_person.id
            test_story.teller_confirmation = "knows"
            await db_session.commit()
        held = await self._hold_story_legacies(db_session)

        test_story.teller_confirmation = "deceased"
        test_story.teller_confirmed_by = test_user.id
        await db_session.commit()
        assert held

    @pytest.mark.asyncio
    async def test_noted_teller_change_passes(
        self,
        db_session: AsyncSession,
        test_story: Story,
        test_person: Person,
    ) -> None:
        held = await self._hold_story_legacies(db_session)
        test_story.teller_person_id = test_person.id
        await note_story_fanout(
            db_session,
            test_story.id,
            {row.legacy_id for row in held},
            "story.updated",
        )
        await db_session.commit()

    @pytest.mark.asyncio
    async def test_create_with_teller_notes_story_created_only(
        self, db_session: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        story = await story_service.create_story(
            db=db_session,
            user_id=test_user.id,
            data=StoryCreate(
                title="Told by Rose",
                content="Body",
                visibility="private",
                legacies=_legacies(test_legacy),
                teller=NewTellerChoice(
                    kind="new", name="Rose Walsh", confirmation="knows"
                ),
            ),
        )
        assert story.teller is not None
        assert await _log(db_session, test_legacy) == [
            ("story.created", "story", story.id)
        ]

    @pytest.mark.asyncio
    async def test_set_change_and_clear_each_note_story_updated(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        choices: list[TellerChoice | None] = [
            SubjectTellerChoice(
                kind="subject", legacy_id=test_legacy.id, confirmation="deceased"
            ),
            NewTellerChoice(kind="new", name="Rose Walsh", confirmation="knows"),
            None,
        ]
        for count, choice in enumerate(choices, start=1):
            await story_service.update_story(
                db=db_session,
                user_id=test_user.id,
                story_id=test_story.id,
                data=StoryUpdate(teller=choice),
                background_tasks=BackgroundTasks(),
            )
            assert (
                await _log(db_session, test_legacy)
                == [("story.updated", "story", test_story.id)] * count
            )

    @pytest.mark.asyncio
    async def test_teller_change_notes_the_claims_the_story_evidences(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        claim, subject, obj = await _seed_claim(db_session, test_legacy, test_story)
        await story_service.update_story(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story.id,
            data=StoryUpdate(
                teller=NewTellerChoice(
                    kind="new", name="Rose Walsh", confirmation="knows"
                )
            ),
            background_tasks=BackgroundTasks(),
        )
        assert sorted(await _log(db_session, test_legacy), key=str) == sorted(
            [
                ("story.updated", "story", test_story.id),
                ("claim.updated", "claim", claim.id),
                ("node.updated", "node", subject.id),
                ("node.updated", "node", obj.id),
            ],
            key=str,
        )

    @pytest.mark.asyncio
    async def test_unchanged_teller_or_confirmation_only_notes_nothing(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        subject = SubjectTellerChoice(
            kind="subject", legacy_id=test_legacy.id, confirmation="deceased"
        )
        await story_service.update_story(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story.id,
            data=StoryUpdate(teller=subject),
            background_tasks=BackgroundTasks(),
        )
        logged = await _log(db_session, test_legacy)

        for choice in (
            subject.model_copy(update={"confirmation": None}),  # keep
            subject.model_copy(update={"confirmation": "knows"}),  # replace
        ):
            await story_service.update_story(
                db=db_session,
                user_id=test_user.id,
                story_id=test_story.id,
                data=StoryUpdate(teller=choice),
                background_tasks=BackgroundTasks(),
            )
        assert await _log(db_session, test_legacy) == logged

        # Clearing an already empty teller is no change either.
        await story_service.update_story(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story.id,
            data=StoryUpdate(teller=None),
            background_tasks=BackgroundTasks(),
        )
        await story_service.update_story(
            db=db_session,
            user_id=test_user.id,
            story_id=test_story.id,
            data=StoryUpdate(teller=None),
            background_tasks=BackgroundTasks(),
        )
        assert len(await _log(db_session, test_legacy)) == len(logged) + 1
