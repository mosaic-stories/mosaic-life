"""World change log for account deletion (world-api-foundation, task 4.3).

Deleting an account removes its stories and its memberships. Members who stay
see that in their legacy's log; legacies the account created are deleted with
it, so nothing may be recorded for them.
"""

from uuid import UUID

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.associations import StoryLegacy
from app.models.knowledge_graph import KgClaim, KgClaimEvidence, KgNode
from app.models.legacy import Legacy, LegacyMember
from app.models.person import Person
from app.models.story import Story
from app.models.user import User
from app.models.world import WorldChange, WorldHead
from tests.test_knowledge_ownership import _delete_account, enforce_foreign_keys  # noqa: F401


async def _story(db: AsyncSession, author: User, *legacies: Legacy) -> Story:
    story = Story(
        author_id=author.id, title="Rose", content="Words.", visibility="private"
    )
    db.add(story)
    await db.flush()
    for i, legacy in enumerate(legacies):
        db.add(
            StoryLegacy(
                story_id=story.id, legacy_id=legacy.id, role="primary", position=i
            )
        )
    await db.flush()
    return story


async def _claim(
    db: AsyncSession, legacy: Legacy, story: Story, key: str
) -> tuple[KgClaim, KgNode]:
    node = KgNode(legacy_id=legacy.id, type="person", name=key, name_key=key)
    db.add(node)
    await db.flush()
    claim = KgClaim(
        legacy_id=legacy.id,
        subject_node_id=node.id,
        predicate="is_a",
        object_value="gardener",
        source_kind="extraction",
        claim_key=f"k-{key}",
    )
    db.add(claim)
    await db.flush()
    db.add(KgClaimEvidence(claim_id=claim.id, story_id=story.id, role="about"))
    return claim, node


async def _log(db: AsyncSession, legacy_id: UUID) -> list[tuple[str, UUID | None]]:
    rows = await db.execute(
        select(WorldChange.kind, WorldChange.ref_id)
        .where(WorldChange.legacy_id == legacy_id)
        .order_by(WorldChange.id)
    )
    return [(kind, ref_id) for kind, ref_id in rows.all()]


class TestAccountDeletion:
    @pytest.mark.asyncio
    async def test_remaining_member_sees_the_removed_stories_and_claims(
        self,
        enforce_foreign_keys: None,  # noqa: F811
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
    ) -> None:
        db_session.add(
            LegacyMember(
                legacy_id=test_legacy.id, user_id=test_user_2.id, role="admirer"
            )
        )
        story = await _story(db_session, test_user_2, test_legacy)
        claim, node = await _claim(db_session, test_legacy, story, "rose")
        await db_session.commit()
        legacy_id, deleted_id = test_legacy.id, test_user_2.id
        story_id, claim_id, node_id = story.id, claim.id, node.id
        head_before = (
            await db_session.execute(
                select(func.coalesce(func.max(WorldHead.version), 0)).where(
                    WorldHead.legacy_id == legacy_id
                )
            )
        ).scalar_one()

        await _delete_account(db_session, deleted_id)

        log = await _log(db_session, legacy_id)
        assert ("story.removed", story_id) in log
        assert ("claim.updated", claim_id) in log
        assert ("node.updated", node_id) in log
        # Nothing is addressed to the departing member: no one could read it.
        assert all(kind != "member.changed" for kind, _ in log)
        head = (
            await db_session.execute(
                select(WorldHead.version).where(WorldHead.legacy_id == legacy_id)
            )
        ).scalar_one()
        assert head > head_before

    @pytest.mark.asyncio
    async def test_legacies_created_by_the_account_are_not_noted(
        self,
        enforce_foreign_keys: None,  # noqa: F811
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
    ) -> None:
        """test_legacy is created by test_user; "other" is created by test_user_2."""
        person = Person(canonical_name="Other")
        db_session.add(person)
        await db_session.flush()
        other = Legacy(
            name="Other",
            created_by=test_user_2.id,
            visibility="private",
            person_id=person.id,
        )
        db_session.add(other)
        await db_session.flush()
        db_session.add_all(
            [
                LegacyMember(
                    legacy_id=other.id, user_id=test_user_2.id, role="creator"
                ),
                LegacyMember(legacy_id=other.id, user_id=test_user.id, role="admirer"),
            ]
        )
        story = await _story(db_session, test_user, test_legacy, other)
        await _claim(db_session, test_legacy, story, "in-doomed")
        other_claim, other_node = await _claim(db_session, other, story, "in-kept")
        await db_session.commit()
        doomed_id, other_id, deleted_id = test_legacy.id, other.id, test_user.id
        story_id, claim_id, node_id = story.id, other_claim.id, other_node.id

        await _delete_account(db_session, deleted_id)

        # Nothing was recorded for the legacy that went with the account.
        assert await _log(db_session, doomed_id) == []
        assert (
            await db_session.execute(
                select(func.count())
                .select_from(WorldHead)
                .where(WorldHead.legacy_id == doomed_id)
            )
        ).scalar_one() == 0
        # The surviving legacy's members see the story and its claim go.
        log = await _log(db_session, other_id)
        assert ("story.removed", story_id) in log
        assert ("claim.updated", claim_id) in log
        assert ("node.updated", node_id) in log
