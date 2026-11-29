"""Route-level tests for the experimental World API knowledge read endpoints.

Covers the visibility matrix from the ``legacy-knowledge`` spec: claims from a
personal story, mixed evidence, another author's draft, ``admirer`` sees
confirmed only, and non-members are refused.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.knowledge_graph import KgNode
from app.models.legacy import Legacy, LegacyMember
from app.models.story import Story
from app.models.user import User
from app.observability.metrics import KNOWLEDGE_READ_DURATION
from app.services import knowledge as k
from app.services.knowledge import EntityMention, StoryKnowledge
from tests.conftest import create_auth_headers_for_user
from tests.kg_support import World, find_claim, make_story

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("knowledge_tripwire")]


def _url(legacy: Legacy, suffix: str = "") -> str:
    return f"/api/world/v1/legacies/{legacy.id}/nodes{suffix}"


async def _get(client: AsyncClient, user: User, url: str, **params: Any) -> Any:
    return await client.get(
        url, headers=create_auth_headers_for_user(user), params=params
    )


def _names(body: dict[str, Any]) -> list[str]:
    return [item["name"] for item in body["items"]]


async def _replace(
    db: AsyncSession, story: Story, legacy: Legacy, *mentions: EntityMention
) -> None:
    await k.replace_story_knowledge(
        db,
        story_id=story.id,
        legacy_id=legacy.id,
        knowledge=StoryKnowledge(entities=mentions, model_id="test-model"),
    )


def _person(name: str) -> EntityMention:
    return EntityMention("person", name, role="about", confidence=0.9)


async def _add_member(db: AsyncSession, legacy: Legacy, user: User, role: str) -> None:
    db.add(LegacyMember(legacy_id=legacy.id, user_id=user.id, role=role))
    await db.commit()


class TestAccess:
    async def test_requires_auth(self, client: AsyncClient, kg_world: World) -> None:
        response = await client.get(_url(kg_world.legacy))
        assert response.status_code == 401

    async def test_non_member_is_refused_without_disclosure(
        self, client: AsyncClient, kg_world: World, test_user_3: User
    ) -> None:
        response = await _get(client, test_user_3, _url(kg_world.legacy))
        assert response.status_code == 403
        body = response.json()
        assert "items" not in body
        assert "Rose" not in json.dumps(body)

    async def test_non_member_cannot_fetch_a_node(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        test_user_3: User,
    ) -> None:
        node = (
            await db_session.execute(select(KgNode).where(KgNode.name == "Aunt Rose"))
        ).scalar_one()
        response = await _get(client, test_user_3, _url(kg_world.legacy, f"/{node.id}"))
        assert response.status_code == 403
        assert "Rose" not in json.dumps(response.json())

    async def test_unknown_legacy_answers_like_non_member(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        response = await _get(
            client,
            kg_world.member,
            f"/api/world/v1/legacies/{uuid4()}/nodes",
        )
        assert response.status_code == 403

    async def test_pending_member_is_refused(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        test_user_3: User,
    ) -> None:
        await _add_member(db_session, kg_world.legacy, test_user_3, "pending")
        response = await _get(client, test_user_3, _url(kg_world.legacy))
        assert response.status_code == 403


class TestListShape:
    async def test_advocate_gets_proposed_claims_with_provenance(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        response = await _get(client, kg_world.member, _url(kg_world.legacy))
        assert response.status_code == 200
        body = response.json()
        assert body["can_review"] is True
        assert body["has_more"] is False
        assert body["next_cursor"] is None
        assert _names(body) == [
            "Aunt Rose",
            "Chicago",
            "Rose's quilt",
            "Springfield",
            "The Great Flood",
        ]

        rose = next(i for i in body["items"] if i["name"] == "Aunt Rose")
        assert rose["type"] == "person"
        assert rose["legacy_id"] == str(kg_world.legacy.id)
        assert rose["can_review"] is True
        identity, family = rose["claims"]
        assert identity["predicate"] == "is_a"
        assert family["predicate"] == "family_of"
        assert family["qualifier"] == "mother's sister"
        assert family["status"] == "proposed"
        assert family["my_mark"] is None
        assert family["confirmed_by"] == []
        assert family["source"]["kind"] == "extraction"
        assert family["source"]["model_id"] == "test-model"
        assert family["source"]["confidence"] == pytest.approx(0.9)
        assert family["source"]["asserted_at"]
        assert family["source"]["asserted_by"] is None
        assert family["object_node"]["name"] == kg_world.legacy.name
        assert family["object_node"]["type"] == "person"

    async def test_subject_entity_is_not_listed_or_fetchable(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
    ) -> None:
        subject = (
            await db_session.execute(
                select(KgNode).where(KgNode.person_id.is_not(None))
            )
        ).scalar_one()
        response = await _get(
            client, kg_world.member, _url(kg_world.legacy, f"/{subject.id}")
        )
        assert response.status_code == 404
        listed = await _get(client, kg_world.member, _url(kg_world.legacy))
        assert subject.name not in _names(listed.json())

    async def test_type_filter(self, client: AsyncClient, kg_world: World) -> None:
        response = await _get(
            client, kg_world.member, _url(kg_world.legacy), type="place"
        )
        assert _names(response.json()) == ["Chicago", "Springfield"]

    async def test_invalid_filters_are_rejected(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        for params in ({"type": "robot"}, {"status": "maybe"}, {"limit": 0}):
            response = await _get(
                client, kg_world.member, _url(kg_world.legacy), **params
            )
            assert response.status_code == 422

    async def test_cursor_pagination_walks_every_entity_once(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        seen: list[str] = []
        cursor: str | None = None
        for _ in range(10):
            params: dict[str, Any] = {"limit": 2}
            if cursor:
                params["cursor"] = cursor
            body = (
                await _get(client, kg_world.member, _url(kg_world.legacy), **params)
            ).json()
            seen.extend(_names(body))
            if not body["has_more"]:
                assert body["next_cursor"] is None
                break
            cursor = body["next_cursor"]
            assert cursor
        assert seen == [
            "Aunt Rose",
            "Chicago",
            "Rose's quilt",
            "Springfield",
            "The Great Flood",
        ]

    async def test_invalid_cursor_is_422(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        response = await _get(
            client, kg_world.member, _url(kg_world.legacy), cursor="not-a-cursor"
        )
        assert response.status_code == 422

    async def test_detail_matches_list_item(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        listed = (await _get(client, kg_world.member, _url(kg_world.legacy))).json()[
            "items"
        ]
        rose = next(i for i in listed if i["name"] == "Aunt Rose")
        response = await _get(
            client, kg_world.member, _url(kg_world.legacy, f"/{rose['id']}")
        )
        assert response.status_code == 200
        assert response.json() == rose

    async def test_node_of_another_legacy_is_not_found(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
    ) -> None:
        node = (
            await db_session.execute(select(KgNode).where(KgNode.name == "Aunt Rose"))
        ).scalar_one()
        response = await _get(
            client, kg_world.owner, _url(kg_world.other_legacy, f"/{node.id}")
        )
        assert response.status_code == 404

    async def test_read_duration_is_observed(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        histogram = KNOWLEDGE_READ_DURATION.labels(operation="nodes.list")
        before = histogram._sum.get()  # type: ignore[attr-defined]
        await _get(client, kg_world.member, _url(kg_world.legacy))
        assert histogram._sum.get() > before  # type: ignore[attr-defined]


class TestVisibilityMatrix:
    async def test_claim_from_personal_story_is_hidden(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
    ) -> None:
        await _replace(
            db_session,
            kg_world.personal_story,
            kg_world.legacy,
            _person("Secret Friend"),
        )
        # Rose is still evidenced by the personal story and by readable ones.
        member_view = await _get(client, kg_world.member, _url(kg_world.legacy))
        assert "Secret Friend" not in _names(member_view.json())
        assert "Secret Friend" not in member_view.text
        # The owner (its author) can read the story, so sees the entity.
        owner_view = await _get(client, kg_world.owner, _url(kg_world.legacy))
        assert "Secret Friend" in _names(owner_view.json())

        node = (
            await db_session.execute(
                select(KgNode).where(KgNode.name == "Secret Friend")
            )
        ).scalar_one()
        hidden = await _get(
            client, kg_world.member, _url(kg_world.legacy, f"/{node.id}")
        )
        missing = await _get(
            client, kg_world.member, _url(kg_world.legacy, f"/{uuid4()}")
        )
        assert hidden.status_code == missing.status_code == 404
        assert hidden.json() == missing.json()

    async def test_mixed_evidence_lists_only_readable_stories(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        # Aunt Rose is evidenced by two readable stories and the owner's
        # personal story.
        member_body = (
            await _get(client, kg_world.member, _url(kg_world.legacy))
        ).json()
        rose = next(i for i in member_body["items"] if i["name"] == "Aunt Rose")
        for claim in rose["claims"]:
            titles = sorted(e["title"] for e in claim["evidence"])
            assert titles == ["Springfield days", "Summer in Chicago"]
        assert str(kg_world.personal_story.id) not in json.dumps(member_body)
        assert "Private thoughts" not in json.dumps(member_body)

        owner_body = (await _get(client, kg_world.owner, _url(kg_world.legacy))).json()
        owner_rose = next(i for i in owner_body["items"] if i["name"] == "Aunt Rose")
        assert sorted(e["title"] for e in owner_rose["claims"][0]["evidence"]) == [
            "Private thoughts",
            "Springfield days",
            "Summer in Chicago",
        ]

    async def test_claim_from_another_authors_draft_is_hidden(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
    ) -> None:
        draft = await make_story(
            db_session, kg_world.owner, kg_world.legacy, "A draft", "private"
        )
        draft.status = "draft"
        await db_session.commit()
        await _replace(db_session, draft, kg_world.legacy, _person("Draft Dan"))

        member_view = await _get(client, kg_world.member, _url(kg_world.legacy))
        assert "Draft Dan" not in member_view.text
        owner_view = await _get(client, kg_world.owner, _url(kg_world.legacy))
        assert "Draft Dan" in _names(owner_view.json())

    async def test_evidence_in_a_story_that_is_not_in_this_legacy_is_ignored(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
    ) -> None:
        await _replace(
            db_session,
            kg_world.linked_story,
            kg_world.other_legacy,
            _person("Other Legacy Person"),
        )
        response = await _get(client, kg_world.member, _url(kg_world.legacy))
        assert "Other Legacy Person" not in response.text


class TestRoleRules:
    async def _admirer(self, db: AsyncSession, kg_world: World, user: User) -> None:
        await _add_member(db, kg_world.legacy, user, "admirer")

    async def test_admirer_sees_confirmed_claims_only(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        test_user_3: User,
    ) -> None:
        await self._admirer(db_session, kg_world, test_user_3)

        empty = await _get(client, test_user_3, _url(kg_world.legacy))
        assert empty.status_code == 200
        assert empty.json()["items"] == []
        assert empty.json()["can_review"] is False

        identity = await find_claim(db_session, "is_a", "Aunt Rose")
        await k.confirm_claim(db_session, identity.id, kg_world.member.id)

        body = (await _get(client, test_user_3, _url(kg_world.legacy))).json()
        assert _names(body) == ["Aunt Rose"]
        rose = body["items"][0]
        assert rose["can_review"] is False
        # Only the confirmed identity claim, not the proposed relationship.
        assert [c["predicate"] for c in rose["claims"]] == ["is_a"]
        claim = rose["claims"][0]
        assert claim["status"] == "confirmed"
        assert claim["confirmed_by"] == [
            {"user_id": str(kg_world.member.id), "name": kg_world.member.name}
        ]
        assert claim["my_mark"] is None

        for status in ("proposed", "disputed"):
            response = await _get(
                client, test_user_3, _url(kg_world.legacy), status=status
            )
            assert response.json()["items"] == []

    async def test_admirer_cannot_fetch_unconfirmed_node(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        test_user_3: User,
    ) -> None:
        await self._admirer(db_session, kg_world, test_user_3)
        node = (
            await db_session.execute(select(KgNode).where(KgNode.name == "Chicago"))
        ).scalar_one()
        response = await _get(client, test_user_3, _url(kg_world.legacy, f"/{node.id}"))
        assert response.status_code == 404

    async def test_admirer_still_respects_story_visibility(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        test_user_3: User,
    ) -> None:
        await self._admirer(db_session, kg_world, test_user_3)
        await _replace(
            db_session, kg_world.personal_story, kg_world.legacy, _person("Hidden Hal")
        )
        hidden = await find_claim(db_session, "is_a", "Hidden Hal")
        await k.confirm_claim(db_session, hidden.id, kg_world.owner.id)
        response = await _get(client, test_user_3, _url(kg_world.legacy))
        assert "Hidden Hal" not in response.text


class TestMarksAndDisputes:
    async def test_my_mark_is_only_the_callers_own(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        family = await find_claim(db_session, "family_of", "Aunt Rose")
        await k.confirm_claim(db_session, family.id, kg_world.member.id)

        def claim_of(body: dict[str, Any]) -> dict[str, Any]:
            rose = next(i for i in body["items"] if i["name"] == "Aunt Rose")
            return next(c for c in rose["claims"] if c["predicate"] == "family_of")

        mine = claim_of(
            (await _get(client, kg_world.member, _url(kg_world.legacy))).json()
        )
        theirs = claim_of(
            (await _get(client, kg_world.owner, _url(kg_world.legacy))).json()
        )
        assert mine["my_mark"] == "confirm"
        assert mine["status"] == theirs["status"] == "confirmed"
        assert theirs["my_mark"] is None

    async def test_disputed_claim_is_left_out_of_default_listing(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        family = await find_claim(db_session, "family_of", "Aunt Rose")
        await k.dispute_claim(db_session, family.id, kg_world.member.id)

        default = (await _get(client, kg_world.owner, _url(kg_world.legacy))).json()
        rose = next(i for i in default["items"] if i["name"] == "Aunt Rose")
        assert [c["predicate"] for c in rose["claims"]] == ["is_a"]

        disputed = (
            await _get(client, kg_world.owner, _url(kg_world.legacy), status="disputed")
        ).json()
        assert _names(disputed) == ["Aunt Rose"]
        claim = disputed["items"][0]["claims"][0]
        assert claim["predicate"] == "family_of"
        assert claim["status"] == "disputed"
        # Other members' marks are not exposed.
        assert claim["my_mark"] is None
        assert claim["confirmed_by"] == []
        mine = (
            await _get(
                client, kg_world.member, _url(kg_world.legacy), status="disputed"
            )
        ).json()
        assert mine["items"][0]["claims"][0]["my_mark"] == "dispute"

    async def test_disputed_entity_leaves_default_listing_with_its_claims(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        identity = await find_claim(db_session, "is_a", "Aunt Rose")
        await k.dispute_claim(db_session, identity.id, kg_world.member.id)

        default = (await _get(client, kg_world.member, _url(kg_world.legacy))).json()
        assert "Aunt Rose" not in _names(default)

        disputed = (
            await _get(
                client, kg_world.member, _url(kg_world.legacy), status="disputed"
            )
        ).json()
        assert _names(disputed) == ["Aunt Rose"]

        # By id a reviewer still reaches it, so a mark can be withdrawn.
        detail = await _get(
            client,
            kg_world.member,
            _url(kg_world.legacy, f"/{identity.subject_node_id}"),
        )
        assert detail.status_code == 200
        statuses = {c["predicate"]: c["status"] for c in detail.json()["claims"]}
        assert statuses == {"is_a": "disputed", "family_of": "proposed"}

    async def test_withdrawn_dispute_returns_the_claim_to_the_listing(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        identity = await find_claim(db_session, "is_a", "Aunt Rose")
        await k.dispute_claim(db_session, identity.id, kg_world.member.id)
        await k.withdraw_claim_vote(db_session, identity.id, kg_world.member.id)
        body = (await _get(client, kg_world.member, _url(kg_world.legacy))).json()
        assert "Aunt Rose" in _names(body)


class TestOpenApi:
    async def test_endpoints_are_documented_as_experimental(
        self, client: AsyncClient
    ) -> None:
        from app.main import app

        schema = app.openapi()
        base = "/api/world/v1/legacies/{legacy_id}"
        for path in (f"{base}/nodes", f"{base}/nodes/{{node_id}}"):
            operation = schema["paths"][path]["get"]
            assert "experimental" in operation["tags"]
            assert operation["x-experimental"] is True
