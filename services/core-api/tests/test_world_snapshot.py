"""World snapshot: query, visibility matrix, route and telemetry.

Covers the first four requirements of the ``world-snapshot`` spec: one-request
read, visibility following knowledge and story rules, self-resolving references,
and disputed claims only on request and only for reviewers.
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.legacy import Legacy, LegacyMember
from app.models.person import Person
from app.models.story import Story
from app.models.user import User
from app.observability.metrics import WORLD_SNAPSHOT_BYTES, WORLD_SNAPSHOT_DURATION
from app.services import knowledge as k
from app.services import world_snapshot as ws
from app.services.knowledge import EntityMention, StoryKnowledge
from app.services.knowledge_read import KnowledgeAccess
from tests.conftest import create_auth_headers_for_user
from tests.kg_support import World, find_claim, make_story

pytestmark = pytest.mark.asyncio


def _url(legacy: Legacy, query: str = "") -> str:
    return f"/api/world/v1/legacies/{legacy.id}/world{query}"


async def _get(client: AsyncClient, user: User, legacy: Legacy, query: str = "") -> Any:
    return await client.get(
        _url(legacy, query), headers=create_auth_headers_for_user(user)
    )


async def _replace(db: AsyncSession, story: Story, legacy: Legacy, *names: str) -> None:
    await k.replace_story_knowledge(
        db,
        story_id=story.id,
        legacy_id=legacy.id,
        knowledge=StoryKnowledge(
            entities=[
                EntityMention("person", n, role="about", confidence=0.9) for n in names
            ],
            model_id="test-model",
        ),
    )


async def _add_member(db: AsyncSession, legacy: Legacy, user: User, role: str) -> None:
    db.add(LegacyMember(legacy_id=legacy.id, user_id=user.id, role=role))
    await db.commit()


def _names(body: dict[str, Any]) -> list[str]:
    return [n["name"] for n in body["nodes"]]


def _titles(body: dict[str, Any]) -> list[str]:
    return [s["title"] for s in body["stories"]]


def _statuses(body: dict[str, Any]) -> set[str]:
    return {c["status"] for c in body["claims"]}


def _assert_references_resolve(body: dict[str, Any]) -> None:
    nodes = {n["id"] for n in body["nodes"]}
    stories = {s["id"] for s in body["stories"]}
    users = {u["id"] for u in body["users"]}
    claim_ids = {c["id"] for c in body["claims"]}
    assert len(claim_ids) == len(body["claims"])
    referenced_nodes: set[str] = set()
    referenced_users = {s["author_id"] for s in body["stories"]}
    referenced_users.update(m["owner_id"] for m in body["media"])
    referenced_users.update(p["user_id"] for p in body["people"] if p["user_id"])
    # Every teller resolves, and every person is some returned story's teller.
    tellers = {s["teller_person_id"] for s in body["stories"]} - {None}
    assert tellers == {p["id"] for p in body["people"]}
    for claim in body["claims"]:
        referenced_nodes.add(claim["subject_node_id"])
        if claim["object_node_id"]:
            referenced_nodes.add(claim["object_node_id"])
        assert claim["evidence"], "evidence is never empty"
        assert {e["story_id"] for e in claim["evidence"]} <= stories
        referenced_users.update(claim["confirmed_by"])
        if claim["source"]["asserted_by"]:
            referenced_users.add(claim["source"]["asserted_by"])
    # Every reference resolves, and every entity is named by a claim.
    assert referenced_nodes == nodes
    assert referenced_users <= users
    assert users == referenced_users
    if body["legacy"]["subject_node_id"]:
        assert body["legacy"]["subject_node_id"] in nodes


class TestFullSnapshot:
    async def test_member_reads_entities_claims_stories_and_users(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        response = await _get(client, kg_world.member, kg_world.legacy)
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/json"
        body = response.json()

        assert body["mode"] == "full"
        assert body["cursor"]
        assert body["present"] is None
        assert body["viewer"] == {"role": "advocate", "can_review": True}
        assert body["legacy"]["id"] == str(kg_world.legacy.id)
        assert body["legacy"]["name"] == kg_world.legacy.name
        assert sorted(_names(body)) == sorted(
            [
                "Aunt Rose",
                "Chicago",
                "Rose's quilt",
                "Springfield",
                "The Great Flood",
                kg_world.legacy.name,
            ]
        )
        # The personal story is not readable by the member; the rest are.
        assert sorted(_titles(body)) == [
            "A neighbour's note",
            "Springfield days",
            "Summer in Chicago",
        ]
        assert {u["name"] for u in body["users"]} == {
            kg_world.owner.name,
            kg_world.member.name,
        }
        family = next(c for c in body["claims"] if c["predicate"] == "family_of")
        assert family["qualifier"] == "mother's sister"
        assert family["status"] == "proposed"
        assert family["source"]["kind"] == "extraction"
        assert family["source"]["model_id"] == "test-model"
        assert family["my_mark"] is None
        assert len(family["evidence"]) == 2
        assert {e["story_id"] for e in family["evidence"]} == {
            str(kg_world.chicago_story.id),
            str(kg_world.springfield_story.id),
        }
        _assert_references_resolve(body)

    async def test_relationship_claim_puts_the_subject_in_nodes(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        body = (await _get(client, kg_world.member, kg_world.legacy)).json()
        subject_id = body["legacy"]["subject_node_id"]
        assert subject_id
        subject = next(n for n in body["nodes"] if n["id"] == subject_id)
        assert subject["name"] == kg_world.legacy.name
        family = next(c for c in body["claims"] if c["predicate"] == "family_of")
        assert family["object_node_id"] == subject_id

    async def test_subject_is_null_until_a_visible_claim_refers_to_it(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        test_user_3: User,
    ) -> None:
        # An admirer sees only confirmed claims. Confirm a claim that does not
        # point at the subject: the subject stays out.
        await _add_member(db_session, kg_world.legacy, test_user_3, "admirer")
        place = await find_claim(db_session, "is_a", "Chicago")
        await k.confirm_claim(db_session, place.id, kg_world.member.id)
        body = (await _get(client, test_user_3, kg_world.legacy)).json()
        assert _names(body) == ["Chicago"]
        assert body["legacy"]["subject_node_id"] is None
        _assert_references_resolve(body)

        family = await find_claim(db_session, "family_of", "Aunt Rose")
        await k.confirm_claim(db_session, family.id, kg_world.member.id)
        body = (await _get(client, test_user_3, kg_world.legacy)).json()
        assert kg_world.legacy.name in _names(body)
        assert body["legacy"]["subject_node_id"]
        _assert_references_resolve(body)

    async def test_empty_legacy_returns_empty_collections_and_a_cursor(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        test_person: Person,
    ) -> None:
        legacy = Legacy(
            name="Nobody yet", created_by=test_user.id, person_id=test_person.id
        )
        db_session.add(legacy)
        await db_session.flush()
        db_session.add(
            LegacyMember(legacy_id=legacy.id, user_id=test_user.id, role="creator")
        )
        await db_session.commit()

        body = (await _get(client, test_user, legacy)).json()
        assert body["nodes"] == body["claims"] == body["stories"] == []
        assert body["media"] == []
        assert body["people"] == []
        assert body["users"] == []
        assert body["cursor"]
        assert body["legacy"] == {
            "id": str(legacy.id),
            "name": "Nobody yet",
            "subject_node_id": None,
        }

    async def test_stories_without_claims_are_listed(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        body = (await _get(client, kg_world.member, kg_world.legacy)).json()
        assert "A neighbour's note" in _titles(body)
        story = next(s for s in body["stories"] if s["title"] == "A neighbour's note")
        assert story["author_id"] == str(kg_world.member.id)
        assert story["visibility"] == "private"
        assert story["status"] == "published"

    async def test_story_of_another_legacy_is_not_listed(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        body = (await _get(client, kg_world.member, kg_world.legacy)).json()
        assert "Linked legacy story" not in _titles(body)

    async def test_ordering_is_deterministic(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        first = (await _get(client, kg_world.member, kg_world.legacy)).json()
        second = (await _get(client, kg_world.member, kg_world.legacy)).json()
        # Cursors are encrypted with a fresh nonce each time; the rest is stable.
        first.pop("cursor"), second.pop("cursor")
        assert first == second

    async def test_collections_are_in_documented_order(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        body = (await _get(client, kg_world.member, kg_world.legacy)).json()
        keys = [(n["name"].casefold(), n["id"]) for n in body["nodes"]]
        assert keys == sorted(keys)
        created = [s["created_at"] for s in body["stories"]]
        assert created == sorted(created)

    async def test_query_count_is_fixed(
        self, db_session: AsyncSession, kg_world: World
    ) -> None:
        access = KnowledgeAccess(
            user_id=kg_world.member.id,
            legacy_id=kg_world.legacy.id,
            role="advocate",
            can_review=True,
        )
        statements: list[str] = []

        def _count(*args: Any) -> None:
            statements.append(str(args[2]))

        engine = db_session.bind.sync_engine  # type: ignore[union-attr]
        event.listen(engine, "before_cursor_execute", _count)
        try:
            await ws.compute_world_view(db_session, access)
            small = len(statements)
            statements.clear()
            # More claims and stories must not add queries.
            extra = await make_story(
                db_session, kg_world.owner, kg_world.legacy, "One more"
            )
            await _replace(
                db_session, extra, kg_world.legacy, "Person A", "Person B", "Person C"
            )
            statements.clear()
            view = await ws.compute_world_view(db_session, access)
        finally:
            event.remove(engine, "before_cursor_execute", _count)
        assert len(view.claims) > 5
        # Ten: header, claims, evidence, stories, entities, marks, media,
        # attachments (story-attachments design D6), tellers (story-told-by
        # design D9), users.
        assert len(statements) == small == 10


class TestVisibilityMatrix:
    async def test_claim_from_another_members_personal_story_is_absent(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
    ) -> None:
        await _replace(
            db_session, kg_world.personal_story, kg_world.legacy, "Secret Friend"
        )
        member_view = (await _get(client, kg_world.member, kg_world.legacy)).json()
        text = str(member_view)
        assert "Secret Friend" not in _names(member_view)
        assert "Secret Friend" not in text
        assert str(kg_world.personal_story.id) not in text
        assert "Private thoughts" not in text
        _assert_references_resolve(member_view)

        owner_view = (await _get(client, kg_world.owner, kg_world.legacy)).json()
        assert "Secret Friend" in _names(owner_view)
        assert "Private thoughts" in _titles(owner_view)
        _assert_references_resolve(owner_view)

    async def test_mixed_evidence_lists_only_readable_stories(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        member = (await _get(client, kg_world.member, kg_world.legacy)).json()
        owner = (await _get(client, kg_world.owner, kg_world.legacy)).json()
        for body, expected in ((member, 2), (owner, 3)):
            family = next(c for c in body["claims"] if c["predicate"] == "family_of")
            assert len(family["evidence"]) == expected
        assert str(kg_world.personal_story.id) not in str(member)

    async def test_another_authors_draft_is_absent_with_its_claims(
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
        await _replace(db_session, draft, kg_world.legacy, "Draft Dan")

        member_view = (await _get(client, kg_world.member, kg_world.legacy)).json()
        assert "A draft" not in _titles(member_view)
        assert "Draft Dan" not in _names(member_view)
        assert str(draft.id) not in str(member_view)
        _assert_references_resolve(member_view)

        owner_view = (await _get(client, kg_world.owner, kg_world.legacy)).json()
        assert "A draft" in _titles(owner_view)
        assert "Draft Dan" in _names(owner_view)

    async def test_admirer_sees_confirmed_claims_only(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        test_user_3: User,
    ) -> None:
        await _add_member(db_session, kg_world.legacy, test_user_3, "admirer")
        empty = (await _get(client, test_user_3, kg_world.legacy)).json()
        assert empty["claims"] == []
        assert empty["nodes"] == []
        assert empty["viewer"] == {"role": "admirer", "can_review": False}
        # Readable stories are still listed.
        assert "Summer in Chicago" in _titles(empty)

        identity = await find_claim(db_session, "is_a", "Aunt Rose")
        await k.confirm_claim(db_session, identity.id, kg_world.member.id)
        body = (await _get(client, test_user_3, kg_world.legacy)).json()
        assert _statuses(body) == {"confirmed"}
        assert _names(body) == ["Aunt Rose"]
        _assert_references_resolve(body)

    async def test_confirmed_claim_puts_the_confirming_member_in_users(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        test_user_3: User,
    ) -> None:
        await _add_member(db_session, kg_world.legacy, test_user_3, "admirer")
        identity = await find_claim(db_session, "is_a", "Chicago")
        await k.confirm_claim(db_session, identity.id, kg_world.member.id)
        body = (await _get(client, test_user_3, kg_world.legacy)).json()
        claim = body["claims"][0]
        assert claim["confirmed_by"] == [str(kg_world.member.id)]
        assert {"id": str(kg_world.member.id), "name": kg_world.member.name} in body[
            "users"
        ]
        assert claim["my_mark"] is None
        mine = (await _get(client, kg_world.member, kg_world.legacy)).json()
        own = next(c for c in mine["claims"] if c["id"] == claim["id"])
        assert own["my_mark"] == "confirm"

    async def test_disputed_claims_only_on_request_and_only_for_reviewers(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        test_user_3: User,
    ) -> None:
        await _add_member(db_session, kg_world.legacy, test_user_3, "admirer")
        family = await find_claim(db_session, "family_of", "Aunt Rose")
        await k.dispute_claim(db_session, family.id, kg_world.member.id)
        chicago = await find_claim(db_session, "is_a", "Chicago")
        await k.confirm_claim(db_session, chicago.id, kg_world.member.id)

        default = (await _get(client, kg_world.member, kg_world.legacy)).json()
        assert "disputed" not in _statuses(default)
        assert str(family.id) not in {c["id"] for c in default["claims"]}
        _assert_references_resolve(default)

        asked = (
            await _get(client, kg_world.member, kg_world.legacy, "?include=disputed")
        ).json()
        disputed = next(c for c in asked["claims"] if c["id"] == str(family.id))
        assert disputed["status"] == "disputed"
        assert disputed["my_mark"] == "dispute"
        assert disputed["confirmed_by"] == []
        _assert_references_resolve(asked)

        admirer = (
            await _get(client, test_user_3, kg_world.legacy, "?include=disputed")
        ).json()
        assert _statuses(admirer) == {"confirmed"}
        _assert_references_resolve(admirer)

    async def test_entity_with_disputed_identity_leaves_with_its_claims(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
    ) -> None:
        identity = await find_claim(db_session, "is_a", "Aunt Rose")
        await k.dispute_claim(db_session, identity.id, kg_world.member.id)

        default = (await _get(client, kg_world.member, kg_world.legacy)).json()
        assert "Aunt Rose" not in _names(default)
        assert not [c for c in default["claims"] if c["predicate"] == "family_of"]
        _assert_references_resolve(default)

        asked = (
            await _get(client, kg_world.member, kg_world.legacy, "?include=disputed")
        ).json()
        assert "Aunt Rose" in _names(asked)
        _assert_references_resolve(asked)

    async def test_include_value_is_validated(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        response = await _get(client, kg_world.member, kg_world.legacy, "?include=all")
        assert response.status_code == 422


class TestAccess:
    async def test_non_member_is_refused_without_content(
        self, client: AsyncClient, kg_world: World, test_user_3: User
    ) -> None:
        response = await _get(client, test_user_3, kg_world.legacy)
        assert response.status_code == 403
        text = response.text
        for secret in ("Rose", "Chicago", "Summer in Chicago", "nodes", "claims"):
            assert secret not in text

    async def test_requires_a_session(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        assert (await client.get(_url(kg_world.legacy))).status_code == 401

    async def test_pending_member_is_refused(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        test_user_3: User,
    ) -> None:
        await _add_member(db_session, kg_world.legacy, test_user_3, "pending")
        assert (await _get(client, test_user_3, kg_world.legacy)).status_code == 403

    async def test_include_disputed_is_ignored_for_non_reviewers_in_the_service(
        self,
        db_session: AsyncSession,
        kg_world: World,
        test_user_3: User,
    ) -> None:
        family = await find_claim(db_session, "family_of", "Aunt Rose")
        await k.dispute_claim(db_session, family.id, kg_world.member.id)
        access = KnowledgeAccess(
            user_id=test_user_3.id,
            legacy_id=kg_world.legacy.id,
            role="admirer",
            can_review=False,
        )
        view = await ws.compute_world_view(db_session, access, include_disputed=True)
        assert view.claims == []


class TestTelemetry:
    async def test_metrics_span_and_log_are_emitted(
        self,
        client: AsyncClient,
        kg_world: World,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        exporter = InMemorySpanExporter()
        provider = TracerProvider()
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        monkeypatch.setattr(ws, "tracer", provider.get_tracer("test"))

        duration = WORLD_SNAPSHOT_DURATION.labels(mode="full")
        duration_before = duration._sum.get()  # type: ignore[attr-defined]
        bytes_before = WORLD_SNAPSHOT_BYTES._sum.get()  # type: ignore[attr-defined]

        with caplog.at_level(logging.INFO, logger="app.services.world_snapshot"):
            response = await _get(client, kg_world.member, kg_world.legacy)

        assert duration._sum.get() > duration_before  # type: ignore[attr-defined]
        assert WORLD_SNAPSHOT_BYTES._sum.get() == bytes_before + len(response.content)  # type: ignore[attr-defined]

        (span,) = [
            s for s in exporter.get_finished_spans() if s.name == "world.snapshot.read"
        ]
        attrs = dict(span.attributes or {})
        body = response.json()
        assert attrs["legacy_id"] == str(kg_world.legacy.id)
        assert attrs["mode"] == "full"
        assert attrs["items.nodes"] == len(body["nodes"])
        assert attrs["items.claims"] == len(body["claims"])
        assert attrs["items.stories"] == len(body["stories"])
        assert attrs["items.users"] == len(body["users"])

        (record,) = [
            r for r in caplog.records if r.getMessage() == "world.snapshot.served"
        ]
        assert record.legacy_id == str(kg_world.legacy.id)  # type: ignore[attr-defined]
        assert record.user_id == str(kg_world.member.id)  # type: ignore[attr-defined]


async def test_cursor_placeholder_is_swappable() -> None:
    access = KnowledgeAccess(
        user_id=uuid4(), legacy_id=UUID(int=1), role="admirer", can_review=False
    )
    assert ws.issue_cursor(access, include_disputed=False, version=0)
