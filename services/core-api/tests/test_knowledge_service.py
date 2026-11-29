"""Tests for the knowledge write service (keys, per-story replace, review marks)."""

import itertools
import logging
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.knowledge_graph import KgClaim, KgClaimEvidence, KgClaimVote, KgNode
from app.models.legacy import Legacy
from app.models.story import Story
from app.models.user import User
from app.observability.metrics import KNOWLEDGE_CLAIMS_UPSERTED, KNOWLEDGE_VOTES
from app.services import knowledge as k
from app.services import story as story_service
from app.services.knowledge import (
    ClaimNotFound,
    EntityMention,
    RelationshipMention,
    StoryKnowledge,
)


def _rose(**kwargs: object) -> EntityMention:
    base: dict[str, object] = {
        "type": "person",
        "name": "Aunt Rose",
        "role": "about",
        "confidence": 0.9,
        "relationship": RelationshipMention("family_of", "mother's sister"),
    }
    base.update(kwargs)
    return EntityMention(**base)  # type: ignore[arg-type]


def _knowledge(*mentions: EntityMention) -> StoryKnowledge:
    return StoryKnowledge(entities=mentions, model_id="test-model")


async def _replace(
    db: AsyncSession, story: Story, legacy: Legacy, *mentions: EntityMention
) -> k.ReplaceResult:
    return await k.replace_story_knowledge(
        db, story_id=story.id, legacy_id=legacy.id, knowledge=_knowledge(*mentions)
    )


async def _count(db: AsyncSession, model: type) -> int:
    return (await db.execute(select(func.count()).select_from(model))).scalar_one()


async def _claim(db: AsyncSession, predicate: str) -> KgClaim:
    return (
        await db.execute(select(KgClaim).where(KgClaim.predicate == predicate))
    ).scalar_one()


async def _snapshot(db: AsyncSession) -> tuple[list[tuple[object, ...]], ...]:
    fresh = {"populate_existing": True}
    nodes = (
        await db.execute(
            select(KgNode).order_by(KgNode.name_key).execution_options(**fresh)
        )
    ).scalars()
    claims = (
        await db.execute(
            select(KgClaim).order_by(KgClaim.claim_key).execution_options(**fresh)
        )
    ).scalars()
    evidence = (
        await db.execute(
            select(KgClaimEvidence)
            .order_by(KgClaimEvidence.id)
            .execution_options(**fresh)
        )
    ).scalars()
    return (
        [(n.id, n.type, n.name, n.name_key, n.person_id) for n in nodes],
        [(c.id, c.claim_key, c.status, c.qualifier, c.confidence) for c in claims],
        [(e.id, e.claim_id, e.story_id, e.role, e.confidence) for e in evidence],
    )


@pytest_asyncio.fixture
async def user_3(db_session: AsyncSession) -> User:
    user = User(
        email="third@example.com",
        google_id="google_test_third",
        provider="google",
        provider_id="google_test_third",
        name="Third User",
        username="third-user-0003",
    )
    db_session.add(user)
    await db_session.commit()
    return user


class TestKeys:
    @pytest.mark.parametrize(
        "variant",
        ["Aunt Rose", "aunt rose", "  Aunt   Rose ", "AUNT\tROSE", "Aunt Rose."],
    )
    def test_name_key_ignores_case_spacing_and_trailing_punctuation(
        self, variant: str
    ) -> None:
        assert k.name_key(variant) == "aunt rose"

    def test_name_key_handles_punctuation_and_unicode(self) -> None:
        assert k.name_key("St. Mary's") == k.name_key("st  marys")
        assert k.name_key("Mary-Ann") == k.name_key("mary ann")
        assert k.name_key("O’Brien") == "obrien"
        assert k.name_key("JOSÉ") == k.name_key("josé")
        assert k.name_key("...") == ""

    def test_claim_key_is_deterministic_and_discriminating(self) -> None:
        a, b = uuid4(), uuid4()
        assert k.claim_key(a, "knew", object_node_id=b) == k.claim_key(
            a, "knew", object_node_id=b
        )
        assert len(k.claim_key(a, "knew", object_node_id=b)) == 64
        assert k.claim_key(a, "knew", object_node_id=b) != k.claim_key(
            a, "family_of", object_node_id=b
        )
        assert k.claim_key(a, "knew", object_node_id=b) != k.claim_key(
            b, "knew", object_node_id=a
        )

    def test_claim_key_object_value_is_normalized(self) -> None:
        a = uuid4()
        assert k.claim_key(a, "born_in", object_value="Springfield ") == k.claim_key(
            a, "born_in", object_value="springfield"
        )

    def test_relationship_predicate_maps_context(self) -> None:
        assert k.relationship_predicate("mother's brother") in k.RELATIONSHIP_PREDICATES
        assert k.relationship_predicate(None) == "knew"
        assert k.relationship_predicate("Aunt") == "family_of"

    def test_names_differing_by_case_resolve_to_same_claim_key(self) -> None:
        subject = uuid4()
        assert k.name_key("Aunt Rose") == k.name_key("aunt  ROSE")
        assert k.claim_key(subject, "is_a") == k.claim_key(subject, "is_a")


class TestReplaceStoryKnowledge:
    @pytest.mark.asyncio
    async def test_creates_subject_entity_claims_and_evidence(
        self,
        db_session: AsyncSession,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        result = await _replace(db_session, test_story, test_legacy, _rose())

        nodes = (await db_session.execute(select(KgNode))).scalars().all()
        by_name = {n.name: n for n in nodes}
        assert set(by_name) == {"Test Legacy", "Aunt Rose"}
        subject = by_name["Test Legacy"]
        assert subject.type == "person"
        assert subject.person_id == test_legacy.person_id
        assert by_name["Aunt Rose"].name_key == "aunt rose"

        identity = await _claim(db_session, "is_a")
        assert identity.subject_node_id == by_name["Aunt Rose"].id
        assert identity.status == "proposed"
        assert identity.source_kind == "extraction"
        assert identity.model_id == "test-model"
        rel = await _claim(db_session, "family_of")
        assert rel.subject_node_id == by_name["Aunt Rose"].id
        assert rel.object_node_id == subject.id
        assert rel.qualifier == "mother's sister"
        assert rel.status == "proposed"

        evidence = {
            e.claim_id: e
            for e in (await db_session.execute(select(KgClaimEvidence))).scalars()
        }
        assert evidence[identity.id].role == "about"
        assert evidence[rel.id].role == "mentions"
        assert {e.story_id for e in evidence.values()} == {test_story.id}

        assert result.claims_upserted == 2
        assert result.claims_created == 2
        assert result.entities_created == 1
        assert result.evidence_rows == 2

        await db_session.refresh(test_story)
        assert test_story.knowledge_extracted_at is not None

    @pytest.mark.asyncio
    async def test_stamps_story_even_when_nothing_found(
        self, db_session: AsyncSession, test_legacy: Legacy, test_story: Story
    ) -> None:
        assert test_story.knowledge_extracted_at is None
        await _replace(db_session, test_story, test_legacy)

        await db_session.refresh(test_story)
        assert test_story.knowledge_extracted_at is not None
        assert await _count(db_session, KgClaim) == 0

    @pytest.mark.asyncio
    async def test_second_story_adds_evidence_and_no_entity(
        self,
        db_session: AsyncSession,
        test_legacy: Legacy,
        test_story: Story,
        test_story_public: Story,
    ) -> None:
        await _replace(db_session, test_story, test_legacy, _rose())
        nodes_before = await _count(db_session, KgNode)
        claims_before = await _count(db_session, KgClaim)

        result = await _replace(
            db_session,
            test_story_public,
            test_legacy,
            _rose(name="  aunt  ROSE ", role="mentions"),
        )

        assert await _count(db_session, KgNode) == nodes_before
        assert await _count(db_session, KgClaim) == claims_before
        assert await _count(db_session, KgClaimEvidence) == 4
        assert result.entities_created == 0
        assert result.claims_created == 0
        identity = await _claim(db_session, "is_a")
        stories = (
            (
                await db_session.execute(
                    select(KgClaimEvidence.story_id).where(
                        KgClaimEvidence.claim_id == identity.id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert set(stories) == {test_story.id, test_story_public.id}

    @pytest.mark.asyncio
    async def test_same_name_in_other_legacy_is_a_separate_entity(
        self,
        db_session: AsyncSession,
        test_legacy: Legacy,
        test_legacy_2: Legacy,
        test_story: Story,
    ) -> None:
        await _replace(db_session, test_story, test_legacy, _rose())
        await _replace(db_session, test_story, test_legacy_2, _rose())

        roses = (
            (await db_session.execute(select(KgNode).where(KgNode.name == "Aunt Rose")))
            .scalars()
            .all()
        )
        assert {n.legacy_id for n in roses} == {test_legacy.id, test_legacy_2.id}

    @pytest.mark.asyncio
    async def test_mentions_of_subject_create_no_claims(
        self, db_session: AsyncSession, test_legacy: Legacy, test_story: Story
    ) -> None:
        await _replace(
            db_session,
            test_story,
            test_legacy,
            _rose(name="test legacy", relationship=None),
        )

        assert await _count(db_session, KgNode) == 1
        assert await _count(db_session, KgClaim) == 0

    @pytest.mark.asyncio
    async def test_repeated_mentions_in_one_story_collapse(
        self, db_session: AsyncSession, test_legacy: Legacy, test_story: Story
    ) -> None:
        await _replace(
            db_session,
            test_story,
            test_legacy,
            _rose(role="mentions", confidence=0.8, relationship=None),
            _rose(name="aunt rose", role="about", confidence=0.95, relationship=None),
        )

        identity = await _claim(db_session, "is_a")
        assert identity.confidence == 0.95
        evidence = (await db_session.execute(select(KgClaimEvidence))).scalar_one()
        assert evidence.role == "about"

    @pytest.mark.asyncio
    async def test_places_events_and_objects_use_given_roles(
        self, db_session: AsyncSession, test_legacy: Legacy, test_story: Story
    ) -> None:
        await _replace(
            db_session,
            test_story,
            test_legacy,
            EntityMention(
                "place", "Springfield", role="set_at", attrs={"type": "city"}
            ),
            EntityMention("event", "Wedding", role="references"),
        )

        place = (
            await db_session.execute(select(KgNode).where(KgNode.type == "place"))
        ).scalar_one()
        assert place.attrs == {"type": "city"}
        roles = set(
            (await db_session.execute(select(KgClaimEvidence.role))).scalars().all()
        )
        assert roles == {"set_at", "references"}

    @pytest.mark.asyncio
    async def test_invalid_input_rejected_before_any_write(
        self, db_session: AsyncSession, test_legacy: Legacy, test_story: Story
    ) -> None:
        with pytest.raises(ValueError):
            await _replace(
                db_session, test_story, test_legacy, EntityMention("animal", "Rex")
            )
        with pytest.raises(ValueError):
            await _replace(
                db_session,
                test_story,
                test_legacy,
                _rose(relationship=RelationshipMention("married_to")),
            )
        assert await _count(db_session, KgNode) == 0

    @pytest.mark.asyncio
    async def test_unknown_story_raises_and_leaves_nothing(
        self, db_session: AsyncSession, test_legacy: Legacy
    ) -> None:
        with pytest.raises(k.KnowledgeError):
            await k.replace_story_knowledge(
                db_session,
                story_id=uuid4(),
                legacy_id=test_legacy.id,
                knowledge=_knowledge(_rose()),
            )
        assert await _count(db_session, KgNode) == 0

    @pytest.mark.asyncio
    async def test_existing_unflagged_node_adopted_as_subject(
        self, db_session: AsyncSession, test_legacy: Legacy, test_story: Story
    ) -> None:
        db_session.add(
            KgNode(
                legacy_id=test_legacy.id,
                type="person",
                name="Test Legacy",
                name_key="test legacy",
            )
        )
        await db_session.commit()

        await _replace(db_session, test_story, test_legacy)

        node = (await db_session.execute(select(KgNode))).scalar_one()
        assert node.person_id == test_legacy.person_id


class TestLifecycle:
    @pytest.mark.asyncio
    async def test_replace_twice_changes_nothing(
        self,
        db_session: AsyncSession,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        mentions = (
            _rose(),
            EntityMention("place", "Springfield", role="set_at"),
        )
        await _replace(db_session, test_story, test_legacy, *mentions)
        first = await _snapshot(db_session)

        result = await _replace(db_session, test_story, test_legacy, *mentions)

        assert await _snapshot(db_session) == first
        assert result.claims_created == 0
        assert result.entities_created == 0
        assert result.claims_orphaned == 0

    @pytest.mark.asyncio
    async def test_upsert_never_alters_status_of_marked_claims(
        self,
        db_session: AsyncSession,
        test_legacy: Legacy,
        test_story: Story,
        test_story_public: Story,
        test_user: User,
        test_user_2: User,
    ) -> None:
        await _replace(db_session, test_story, test_legacy, _rose())
        identity = await _claim(db_session, "is_a")
        rel = await _claim(db_session, "family_of")
        await k.confirm_claim(db_session, identity.id, test_user.id)
        await k.dispute_claim(db_session, rel.id, test_user_2.id)

        # Same story again, and another story finding the same claims.
        await _replace(db_session, test_story, test_legacy, _rose())
        await _replace(db_session, test_story_public, test_legacy, _rose())

        db_session.expire_all()
        assert (await _claim(db_session, "is_a")).status == "confirmed"
        assert (await _claim(db_session, "family_of")).status == "disputed"

    @pytest.mark.asyncio
    async def test_orphaned_claim_without_marks_is_deleted(
        self, db_session: AsyncSession, test_legacy: Legacy, test_story: Story
    ) -> None:
        await _replace(db_session, test_story, test_legacy, _rose())

        result = await _replace(db_session, test_story, test_legacy)

        assert await _count(db_session, KgClaim) == 0
        assert await _count(db_session, KgClaimEvidence) == 0
        # Only the subject entity remains.
        node = (await db_session.execute(select(KgNode))).scalar_one()
        assert node.person_id == test_legacy.person_id
        assert result.claims_orphaned == 2
        assert result.claims_deleted == 2
        assert result.entities_deleted == 1

    @pytest.mark.asyncio
    async def test_orphaned_claim_with_marks_is_kept_and_revived_by_id(
        self,
        db_session: AsyncSession,
        test_legacy: Legacy,
        test_story: Story,
        test_user: User,
    ) -> None:
        await _replace(db_session, test_story, test_legacy, _rose())
        identity = await _claim(db_session, "is_a")
        identity_id = identity.id
        await k.dispute_claim(db_session, identity_id, test_user.id)

        result = await _replace(db_session, test_story, test_legacy)

        # The marked identity claim and its entity survive without evidence;
        # the unmarked relationship claim goes.
        assert result.claims_orphaned == 2
        assert result.claims_deleted == 1
        kept = (await db_session.execute(select(KgClaim))).scalar_one()
        assert kept.id == identity_id
        assert await _count(db_session, KgClaimEvidence) == 0
        assert await _count(db_session, KgNode) == 2

        # Edited back in: same claim, still disputed.
        await _replace(db_session, test_story, test_legacy, _rose())
        db_session.expire_all()
        revived = await _claim(db_session, "is_a")
        assert revived.id == identity_id
        assert revived.status == "disputed"
        assert await _count(db_session, KgNode) == 2

    @pytest.mark.asyncio
    async def test_claim_survives_while_another_story_still_evidences_it(
        self,
        db_session: AsyncSession,
        test_legacy: Legacy,
        test_story: Story,
        test_story_public: Story,
    ) -> None:
        await _replace(db_session, test_story, test_legacy, _rose())
        await _replace(db_session, test_story_public, test_legacy, _rose())

        await _replace(db_session, test_story, test_legacy)

        assert await _count(db_session, KgClaim) == 2
        remaining = (
            (await db_session.execute(select(KgClaimEvidence.story_id))).scalars().all()
        )
        assert set(remaining) == {test_story_public.id}

    @pytest.mark.asyncio
    async def test_replace_is_scoped_to_one_legacy(
        self,
        db_session: AsyncSession,
        test_legacy: Legacy,
        test_legacy_2: Legacy,
        test_story: Story,
    ) -> None:
        await _replace(db_session, test_story, test_legacy, _rose())
        await _replace(db_session, test_story, test_legacy_2, _rose())

        await _replace(db_session, test_story, test_legacy_2)

        claims = (await db_session.execute(select(KgClaim))).scalars().all()
        assert {c.legacy_id for c in claims} == {test_legacy.id}


class TestStoryDeletion:
    """Knowledge follows its stories: deleting a story applies the orphan rule."""

    @pytest.mark.asyncio
    async def test_entity_evidenced_only_by_deleted_story_is_gone(
        self,
        db_session: AsyncSession,
        test_legacy: Legacy,
        test_story: Story,
        test_user: User,
    ) -> None:
        await _replace(db_session, test_story, test_legacy, _rose())

        await story_service.delete_story(db_session, test_user.id, test_story.id)

        assert await _count(db_session, KgClaim) == 0
        assert await _count(db_session, KgClaimEvidence) == 0
        node = (await db_session.execute(select(KgNode))).scalar_one()
        assert node.person_id == test_legacy.person_id  # only the subject remains

    @pytest.mark.asyncio
    async def test_entity_with_other_evidence_remains(
        self,
        db_session: AsyncSession,
        test_legacy: Legacy,
        test_story: Story,
        test_story_public: Story,
        test_user: User,
    ) -> None:
        await _replace(db_session, test_story, test_legacy, _rose())
        await _replace(db_session, test_story_public, test_legacy, _rose())

        await story_service.delete_story(db_session, test_user.id, test_story.id)

        assert await _count(db_session, KgClaim) == 2
        assert await _count(db_session, KgNode) == 2
        remaining = (
            (await db_session.execute(select(KgClaimEvidence.story_id))).scalars().all()
        )
        assert set(remaining) == {test_story_public.id}

    @pytest.mark.asyncio
    async def test_claim_with_marks_survives_deletion_without_evidence(
        self,
        db_session: AsyncSession,
        test_legacy: Legacy,
        test_story: Story,
        test_user: User,
    ) -> None:
        await _replace(db_session, test_story, test_legacy, _rose())
        identity_id = (await _claim(db_session, "is_a")).id
        await k.dispute_claim(db_session, identity_id, test_user.id)

        await story_service.delete_story(db_session, test_user.id, test_story.id)

        kept = (await db_session.execute(select(KgClaim))).scalar_one()
        assert kept.id == identity_id
        assert kept.status == "disputed"
        assert await _count(db_session, KgClaimEvidence) == 0

    @pytest.mark.asyncio
    async def test_remove_story_knowledge_sweeps_every_legacy(
        self,
        db_session: AsyncSession,
        test_legacy: Legacy,
        test_legacy_2: Legacy,
        test_story: Story,
        test_story_public: Story,
    ) -> None:
        await _replace(db_session, test_story, test_legacy, _rose())
        await _replace(db_session, test_story, test_legacy_2, _rose())
        await _replace(db_session, test_story_public, test_legacy_2, _rose())

        result = await k.remove_story_knowledge(db_session, test_story.id)
        await db_session.commit()

        assert result.claims_orphaned == 2  # legacy 1's two claims
        assert result.claims_deleted == 2
        claims = (await db_session.execute(select(KgClaim))).scalars().all()
        assert {c.legacy_id for c in claims} == {test_legacy_2.id}
        assert len(claims) == 2

    @pytest.mark.asyncio
    async def test_remove_story_knowledge_without_evidence_is_a_noop(
        self, db_session: AsyncSession, test_story: Story
    ) -> None:
        result = await k.remove_story_knowledge(db_session, test_story.id)
        assert result == k.ReplaceResult()


async def _make_claim(db: AsyncSession, legacy: Legacy, story: Story) -> UUID:
    await _replace(db, story, legacy, _rose(relationship=None))
    return (await _claim(db, "is_a")).id


class TestVotes:
    @pytest.mark.asyncio
    async def test_confirm_dispute_withdraw_and_idempotence(
        self,
        db_session: AsyncSession,
        test_legacy: Legacy,
        test_story: Story,
        test_user: User,
    ) -> None:
        claim_id = await _make_claim(db_session, test_legacy, test_story)

        claim = await k.confirm_claim(db_session, claim_id, test_user.id)
        assert claim.status == "confirmed"
        claim = await k.confirm_claim(db_session, claim_id, test_user.id)
        assert claim.status == "confirmed"
        assert await _count(db_session, KgClaimVote) == 1

        # Changing a mark replaces it.
        claim = await k.dispute_claim(db_session, claim_id, test_user.id)
        assert claim.status == "disputed"
        assert await _count(db_session, KgClaimVote) == 1
        vote = (await db_session.execute(select(KgClaimVote))).scalar_one()
        assert vote.vote == "dispute"

        claim = await k.withdraw_claim_vote(db_session, claim_id, test_user.id)
        assert claim.status == "proposed"
        assert await _count(db_session, KgClaimVote) == 0
        claim = await k.withdraw_claim_vote(db_session, claim_id, test_user.id)
        assert claim.status == "proposed"

    @pytest.mark.asyncio
    async def test_unknown_claim_and_invalid_vote(
        self, db_session: AsyncSession, test_user: User
    ) -> None:
        user_id = test_user.id  # a failed call rolls back and expires fixtures
        with pytest.raises(ClaimNotFound):
            await k.confirm_claim(db_session, uuid4(), user_id)
        with pytest.raises(ValueError):
            await k.set_claim_vote(
                db_session, claim_id=uuid4(), user_id=user_id, vote="maybe"
            )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "marks",
        list(itertools.product((None, "confirm", "dispute"), repeat=3)),
        ids=lambda marks: "-".join(m or "none" for m in marks),
    )
    async def test_status_for_every_combination_of_standing_marks(
        self,
        db_session: AsyncSession,
        test_legacy: Legacy,
        test_story: Story,
        test_user: User,
        test_user_2: User,
        user_3: User,
        marks: tuple[str | None, str | None, str | None],
    ) -> None:
        claim_id = await _make_claim(db_session, test_legacy, test_story)
        users = (test_user, test_user_2, user_3)

        for user, mark in zip(users, marks, strict=True):
            if mark is not None:
                await k.set_claim_vote(
                    db_session, claim_id=claim_id, user_id=user.id, vote=mark
                )

        if "dispute" in marks:
            expected = "disputed"
        elif "confirm" in marks:
            expected = "confirmed"
        else:
            expected = "proposed"
        db_session.expire_all()
        stored = (
            await db_session.execute(
                select(KgClaim.status).where(KgClaim.id == claim_id)
            )
        ).scalar_one()
        assert stored == expected
        assert k.derive_status(m for m in marks if m) == expected

    @pytest.mark.asyncio
    async def test_withdrawing_the_only_dispute_restores_confirmed(
        self,
        db_session: AsyncSession,
        test_legacy: Legacy,
        test_story: Story,
        test_user: User,
        test_user_2: User,
    ) -> None:
        claim_id = await _make_claim(db_session, test_legacy, test_story)
        await k.confirm_claim(db_session, claim_id, test_user.id)
        claim = await k.dispute_claim(db_session, claim_id, test_user_2.id)
        assert claim.status == "disputed"

        claim = await k.withdraw_claim_vote(db_session, claim_id, test_user_2.id)
        assert claim.status == "confirmed"


def _counter(counter: object, **labels: str) -> float:
    return counter.labels(**labels)._value.get()  # type: ignore[attr-defined,no-any-return]


class TestObservability:
    @pytest.mark.asyncio
    async def test_claims_upserted_counter_increments(
        self, db_session: AsyncSession, test_legacy: Legacy, test_story: Story
    ) -> None:
        identity = {"predicate": "is_a", "source": "extraction"}
        family = {"predicate": "family_of", "source": "extraction"}
        before = (
            _counter(KNOWLEDGE_CLAIMS_UPSERTED, **identity),
            _counter(KNOWLEDGE_CLAIMS_UPSERTED, **family),
        )

        await _replace(db_session, test_story, test_legacy, _rose())
        await _replace(db_session, test_story, test_legacy, _rose())

        after = (
            _counter(KNOWLEDGE_CLAIMS_UPSERTED, **identity),
            _counter(KNOWLEDGE_CLAIMS_UPSERTED, **family),
        )
        assert after == (before[0] + 2, before[1] + 2)

    @pytest.mark.asyncio
    async def test_votes_counter_counts_changes_only(
        self,
        db_session: AsyncSession,
        test_legacy: Legacy,
        test_story: Story,
        test_user: User,
    ) -> None:
        claim_id = await _make_claim(db_session, test_legacy, test_story)
        confirms = _counter(KNOWLEDGE_VOTES, vote="confirm")
        disputes = _counter(KNOWLEDGE_VOTES, vote="dispute")
        withdraws = _counter(KNOWLEDGE_VOTES, vote="withdraw")

        await k.confirm_claim(db_session, claim_id, test_user.id)
        await k.confirm_claim(db_session, claim_id, test_user.id)  # no-op
        await k.dispute_claim(db_session, claim_id, test_user.id)
        await k.withdraw_claim_vote(db_session, claim_id, test_user.id)
        await k.withdraw_claim_vote(db_session, claim_id, test_user.id)  # no-op

        assert _counter(KNOWLEDGE_VOTES, vote="confirm") == confirms + 1
        assert _counter(KNOWLEDGE_VOTES, vote="dispute") == disputes + 1
        assert _counter(KNOWLEDGE_VOTES, vote="withdraw") == withdraws + 1

    @pytest.mark.asyncio
    async def test_log_events_carry_identifiers(
        self,
        db_session: AsyncSession,
        test_legacy: Legacy,
        test_story: Story,
        test_user: User,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        with caplog.at_level(logging.INFO, logger="app.services.knowledge"):
            claim_id = await _make_claim(db_session, test_legacy, test_story)
            await k.confirm_claim(db_session, claim_id, test_user.id)

        records = {r.getMessage(): r for r in caplog.records}
        replaced = records["knowledge.story.replaced"]
        assert replaced.legacy_id == str(test_legacy.id)  # type: ignore[attr-defined]
        assert replaced.story_id == str(test_story.id)  # type: ignore[attr-defined]
        voted = records["knowledge.claim.voted"]
        assert voted.claim_id == str(claim_id)  # type: ignore[attr-defined]
        assert voted.user_id == str(test_user.id)  # type: ignore[attr-defined]
        assert voted.legacy_id == str(test_legacy.id)  # type: ignore[attr-defined]
