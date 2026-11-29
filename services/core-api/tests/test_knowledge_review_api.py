"""Route-level tests for the experimental World API review endpoints.

Covers the ``legacy-knowledge`` review scenarios: confirming, changing a mark,
withdrawing, ``admirer`` refused, a claim the caller cannot see answering like
one that does not exist, non-members refused, and status recalculation.
"""

from __future__ import annotations

import json
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.knowledge_graph import KgClaim, KgClaimVote
from app.models.legacy import Legacy, LegacyMember
from app.models.story import Story
from app.models.user import User
from app.services import knowledge as k
from app.services.knowledge import EntityMention, StoryKnowledge
from tests.conftest import create_auth_headers_for_user
from tests.kg_support import World, find_claim

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("knowledge_tripwire")]


def _url(legacy: Legacy, claim_id: UUID, action: str) -> str:
    return f"/api/world/v1/legacies/{legacy.id}/claims/{claim_id}/{action}"


async def _post(
    client: AsyncClient,
    user: User,
    legacy: Legacy,
    claim_id: UUID,
    action: str,
    **extra_headers: str,
) -> Response:
    headers = {**create_auth_headers_for_user(user), **extra_headers}
    return await client.post(_url(legacy, claim_id, action), headers=headers)


async def _vote_rows(db: AsyncSession, claim_id: UUID) -> list[KgClaimVote]:
    return list(
        (
            await db.execute(
                select(KgClaimVote)
                .where(KgClaimVote.claim_id == claim_id)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )


async def _status(db: AsyncSession, claim_id: UUID) -> str:
    return (
        await db.execute(select(KgClaim.status).where(KgClaim.id == claim_id))
    ).scalar_one()


async def _rose_claim(db: AsyncSession) -> KgClaim:
    return await find_claim(db, "family_of", "Aunt Rose")


async def _seed_entity(
    db: AsyncSession, story: Story, legacy: Legacy, name: str
) -> KgClaim:
    await k.replace_story_knowledge(
        db,
        story_id=story.id,
        legacy_id=legacy.id,
        knowledge=StoryKnowledge(
            entities=[EntityMention("person", name, role="about", confidence=0.9)],
            model_id="test-model",
        ),
    )
    return await find_claim(db, "is_a", name)


async def _add_member(db: AsyncSession, legacy: Legacy, user: User, role: str) -> None:
    db.add(LegacyMember(legacy_id=legacy.id, user_id=user.id, role=role))
    await db.commit()


class TestConfirm:
    async def test_requires_auth(self, client: AsyncClient, kg_world: World) -> None:
        response = await client.post(_url(kg_world.legacy, uuid4(), "confirm"))
        assert response.status_code == 401

    async def test_advocate_confirms_and_status_is_recalculated(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        claim = await _rose_claim(db_session)
        assert claim.status == "proposed"

        response = await _post(
            client, kg_world.member, kg_world.legacy, claim.id, "confirm"
        )

        assert response.status_code == 200
        body = response.json()
        assert body["id"] == str(claim.id)
        assert body["status"] == "confirmed"
        assert body["my_mark"] == "confirm"
        assert [m["user_id"] for m in body["confirmed_by"]] == [str(kg_world.member.id)]
        assert body["evidence"], "evidence is returned after the mark"
        assert await _status(db_session, claim.id) == "confirmed"

    async def test_repeated_requests_leave_one_mark(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        claim = await _rose_claim(db_session)
        first = await _post(
            client, kg_world.member, kg_world.legacy, claim.id, "confirm"
        )
        second = await _post(
            client, kg_world.member, kg_world.legacy, claim.id, "confirm"
        )

        assert first.status_code == second.status_code == 200
        assert first.json() == second.json()
        rows = await _vote_rows(db_session, claim.id)
        assert len(rows) == 1
        assert rows[0].vote == "confirm"
        total = (
            await db_session.execute(select(func.count()).select_from(KgClaimVote))
        ).scalar_one()
        assert total == 1

    async def test_owner_may_review(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        claim = await _rose_claim(db_session)
        response = await _post(
            client, kg_world.owner, kg_world.legacy, claim.id, "confirm"
        )
        assert response.status_code == 200
        assert response.json()["status"] == "confirmed"


class TestChangeMark:
    async def test_confirm_then_dispute_replaces_the_mark(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        claim = await _rose_claim(db_session)
        await _post(client, kg_world.member, kg_world.legacy, claim.id, "confirm")

        response = await _post(
            client, kg_world.member, kg_world.legacy, claim.id, "dispute"
        )

        # A claim just disputed is still returned to the reviewer who disputed it.
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "disputed"
        assert body["my_mark"] == "dispute"
        assert body["confirmed_by"] == []
        rows = await _vote_rows(db_session, claim.id)
        assert len(rows) == 1
        assert rows[0].vote == "dispute"

    async def test_members_disagreeing_makes_the_claim_disputed(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        claim = await _rose_claim(db_session)
        await _post(client, kg_world.owner, kg_world.legacy, claim.id, "confirm")
        response = await _post(
            client, kg_world.member, kg_world.legacy, claim.id, "dispute"
        )
        assert response.json()["status"] == "disputed"
        assert len(await _vote_rows(db_session, claim.id)) == 2

        # Withdrawing the only dispute leaves the confirm standing.
        response = await _post(
            client, kg_world.member, kg_world.legacy, claim.id, "withdraw"
        )
        body = response.json()
        assert body["status"] == "confirmed"
        assert [m["user_id"] for m in body["confirmed_by"]] == [str(kg_world.owner.id)]
        assert body["my_mark"] is None


class TestWithdraw:
    async def test_withdraw_returns_the_claim_to_proposed(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        claim = await _rose_claim(db_session)
        await _post(client, kg_world.member, kg_world.legacy, claim.id, "confirm")

        response = await _post(
            client, kg_world.member, kg_world.legacy, claim.id, "withdraw"
        )

        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "proposed"
        assert body["confirmed_by"] == []
        assert body["my_mark"] is None
        assert await _vote_rows(db_session, claim.id) == []

    async def test_withdraw_without_a_mark_is_a_no_op(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        claim = await _rose_claim(db_session)
        response = await _post(
            client, kg_world.member, kg_world.legacy, claim.id, "withdraw"
        )
        assert response.status_code == 200
        assert response.json()["status"] == "proposed"
        assert await _vote_rows(db_session, claim.id) == []

    async def test_a_disputed_claim_can_be_recovered(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        claim = await _rose_claim(db_session)
        await _post(client, kg_world.member, kg_world.legacy, claim.id, "dispute")
        response = await _post(
            client, kg_world.member, kg_world.legacy, claim.id, "withdraw"
        )
        assert response.status_code == 200
        assert response.json()["status"] == "proposed"


class TestRefusals:
    @pytest.mark.parametrize("action", ["confirm", "dispute", "withdraw"])
    async def test_admirer_is_refused_and_no_mark_is_stored(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        test_user_3: User,
        action: str,
    ) -> None:
        await _add_member(db_session, kg_world.legacy, test_user_3, "admirer")
        claim = await _rose_claim(db_session)

        response = await _post(client, test_user_3, kg_world.legacy, claim.id, action)

        assert response.status_code == 403
        assert await _vote_rows(db_session, claim.id) == []
        assert await _status(db_session, claim.id) == "proposed"

    async def test_admirer_cannot_probe_for_claim_existence(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        test_user_3: User,
    ) -> None:
        await _add_member(db_session, kg_world.legacy, test_user_3, "admirer")
        claim = await _rose_claim(db_session)

        real = await _post(client, test_user_3, kg_world.legacy, claim.id, "confirm")
        missing = await _post(client, test_user_3, kg_world.legacy, uuid4(), "confirm")

        assert real.status_code == missing.status_code == 403
        assert real.json() == missing.json()

    async def test_non_member_is_refused_without_disclosure(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        test_user_3: User,
    ) -> None:
        claim = await _rose_claim(db_session)
        response = await _post(
            client, test_user_3, kg_world.legacy, claim.id, "confirm"
        )
        assert response.status_code == 403
        assert "Rose" not in json.dumps(response.json())
        assert await _vote_rows(db_session, claim.id) == []

    async def test_pending_member_is_refused(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        test_user_3: User,
    ) -> None:
        await _add_member(db_session, kg_world.legacy, test_user_3, "pending")
        claim = await _rose_claim(db_session)
        response = await _post(
            client, test_user_3, kg_world.legacy, claim.id, "confirm"
        )
        assert response.status_code == 403
        assert await _vote_rows(db_session, claim.id) == []

    async def test_foreign_origin_is_rejected_by_csrf_check(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        claim = await _rose_claim(db_session)
        response = await _post(
            client,
            kg_world.member,
            kg_world.legacy,
            claim.id,
            "confirm",
            Origin="https://evil.example",
        )
        assert response.status_code == 403
        assert response.json() == {"detail": "Origin/Referer mismatch"}
        assert await _vote_rows(db_session, claim.id) == []


class TestNotFound:
    async def test_claim_the_caller_cannot_see_answers_like_a_missing_one(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        # Evidenced only by the owner's personal story: the advocate cannot read it.
        hidden = await _seed_entity(
            db_session, kg_world.personal_story, kg_world.legacy, "Uncle Hidden"
        )

        hidden_response = await _post(
            client, kg_world.member, kg_world.legacy, hidden.id, "confirm"
        )
        missing_response = await _post(
            client, kg_world.member, kg_world.legacy, uuid4(), "confirm"
        )

        assert hidden_response.status_code == missing_response.status_code == 404
        assert hidden_response.json() == missing_response.json()
        assert "Hidden" not in json.dumps(hidden_response.json())
        assert await _vote_rows(db_session, hidden.id) == []
        assert await _status(db_session, hidden.id) == "proposed"

    @pytest.mark.parametrize("action", ["confirm", "dispute", "withdraw"])
    async def test_every_action_hides_unseen_claims(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        action: str,
    ) -> None:
        hidden = await _seed_entity(
            db_session, kg_world.personal_story, kg_world.legacy, "Uncle Hidden"
        )
        response = await _post(
            client, kg_world.member, kg_world.legacy, hidden.id, action
        )
        assert response.status_code == 404
        assert await _vote_rows(db_session, hidden.id) == []

    async def test_the_author_can_review_their_own_personal_story_claim(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        hidden = await _seed_entity(
            db_session, kg_world.personal_story, kg_world.legacy, "Uncle Hidden"
        )
        response = await _post(
            client, kg_world.owner, kg_world.legacy, hidden.id, "confirm"
        )
        assert response.status_code == 200
        assert response.json()["status"] == "confirmed"

    async def test_claim_in_another_legacy_is_not_found(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        other = await _seed_entity(
            db_session, kg_world.linked_story, kg_world.other_legacy, "Cousin Far"
        )
        response = await _post(
            client, kg_world.owner, kg_world.legacy, other.id, "confirm"
        )
        assert response.status_code == 404
        assert await _vote_rows(db_session, other.id) == []

    async def test_unknown_claim_is_not_found(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        response = await _post(
            client, kg_world.member, kg_world.legacy, uuid4(), "dispute"
        )
        assert response.status_code == 404
        assert response.json() == {"detail": "Claim not found"}
