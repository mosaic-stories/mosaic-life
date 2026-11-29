"""Tests for the PostgreSQL KnowledgeGraph over seeded knowledge rows."""

from __future__ import annotations

from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.knowledge_graph import KnowledgeGraph, PostgresKnowledgeGraph
from app.models.knowledge_graph import KgNode
from app.providers.registry import ProviderRegistry
from app.services import knowledge as k
from tests.kg_support import World, find_claim


def _by(rows: list[dict[str, object]], key: str, value: object) -> list[dict]:  # type: ignore[type-arg]
    return [r for r in rows if r.get(key) == value]


def _story_ids(rows: list[dict[str, object]]) -> set[str]:
    return {str(r["story_id"]) for r in rows if r.get("story_id")}


async def _node_id(db: AsyncSession, name: str) -> UUID:
    return (await db.execute(select(KgNode.id).where(KgNode.name == name))).scalar_one()


class TestInterface:
    def test_postgres_implementation_is_a_knowledge_graph(self) -> None:
        assert isinstance(PostgresKnowledgeGraph(), KnowledgeGraph)

    def test_interface_exposes_only_reads(self) -> None:
        assert KnowledgeGraph.__abstractmethods__ == {
            "get_connections",
            "get_related_stories",
            "health_check",
        }

    @pytest.mark.asyncio
    async def test_health_check_true_when_view_exists(
        self, knowledge_graph: PostgresKnowledgeGraph
    ) -> None:
        assert await knowledge_graph.health_check() is True

    @pytest.mark.asyncio
    async def test_health_check_false_when_store_unreachable(self) -> None:
        factory = MagicMock(side_effect=RuntimeError("down"))
        assert await PostgresKnowledgeGraph(factory).health_check() is False


class TestRegistry:
    def test_graph_adapter_is_none_when_augmentation_disabled(self) -> None:
        registry = ProviderRegistry(MagicMock(graph_augmentation_enabled=False))
        assert registry.get_graph_adapter() is None
        assert registry.get_graph_context_service() is None

    def test_graph_adapter_is_postgres_when_augmentation_enabled(self) -> None:
        registry = ProviderRegistry(MagicMock(graph_augmentation_enabled=True))
        # PostgreSQL only; no external graph settings are consulted.
        assert isinstance(registry.get_graph_adapter(), PostgresKnowledgeGraph)


class TestConnections:
    @pytest.mark.asyncio
    async def test_subject_hop_one_returns_legacy_stories_and_people(
        self, knowledge_graph: PostgresKnowledgeGraph, kg_world: World
    ) -> None:
        rows = await knowledge_graph.get_connections(
            "Person", str(kg_world.legacy.person_id), depth=1
        )

        stories = _by(rows, "label", "Story")
        assert {s["story_id"] for s in stories} == {
            str(s.id)
            for s in (
                kg_world.chicago_story,
                kg_world.springfield_story,
                kg_world.member_story,
                kg_world.personal_story,
            )
        }
        for s in stories:
            assert s["relationship"] == "WRITTEN_ABOUT"
            assert s["hop"] == 1
            assert s["legacy_id"] == str(kg_world.legacy.id)
            assert s["node_id"] == s["story_id"]

        rose = _by(rows, "name", "Aunt Rose")
        assert len(rose) == 1
        assert rose[0]["label"] == "Person"
        assert rose[0]["relationship"] == "FAMILY_OF"
        assert rose[0]["hop"] == 1
        assert "story_id" not in rose[0]

        # A member's declared relationship (categorized) is a Person too.
        member = _by(rows, "node_id", str(kg_world.member.id))
        assert member[0]["relationship"] == "FRIENDS_WITH"
        assert member[0]["name"] == kg_world.member.name

    @pytest.mark.asyncio
    async def test_origin_may_be_the_entity_id(
        self,
        knowledge_graph: PostgresKnowledgeGraph,
        kg_world: World,
        db_session: AsyncSession,
    ) -> None:
        subject_id = (
            await db_session.execute(
                select(KgNode.id).where(KgNode.person_id == kg_world.legacy.person_id)
            )
        ).scalar_one()
        by_person = await knowledge_graph.get_connections(
            "Person", str(kg_world.legacy.person_id)
        )
        by_node = await knowledge_graph.get_connections("Person", str(subject_id))
        assert by_person == by_node

    @pytest.mark.asyncio
    async def test_social_rel_types_return_people_only(
        self, knowledge_graph: PostgresKnowledgeGraph, kg_world: World
    ) -> None:
        rows = await knowledge_graph.get_connections(
            "Person",
            str(kg_world.legacy.person_id),
            rel_types=["FAMILY_OF", "KNEW", "WORKED_WITH", "FRIENDS_WITH"],
            depth=2,
        )

        assert {r["relationship"] for r in rows} == {"FAMILY_OF", "FRIENDS_WITH"}
        assert all(r["label"] == "Person" and "story_id" not in r for r in rows)

    @pytest.mark.asyncio
    async def test_depth_two_reaches_entities_with_their_stories(
        self, knowledge_graph: PostgresKnowledgeGraph, kg_world: World
    ) -> None:
        rows = await knowledge_graph.get_connections(
            "Person", str(kg_world.legacy.person_id), depth=2
        )

        chicago = _by(rows, "name", "Chicago")
        assert [(r["label"], r["story_id"], r["relationship"]) for r in chicago] == [
            ("Place", str(kg_world.chicago_story.id), "TOOK_PLACE_AT")
        ]
        assert chicago[0]["hop"] == 1  # distance to the story, not the entity

        flood = _by(rows, "name", "The Great Flood")
        assert flood[0]["label"] == "Event"
        assert flood[0]["period"] == "1970s"
        assert flood[0]["relationship"] == "REFERENCES"

        quilt_stories = {r["story_id"] for r in _by(rows, "name", "Rose's quilt")}
        assert quilt_stories == {str(kg_world.springfield_story.id)}

    @pytest.mark.asyncio
    async def test_unknown_or_malformed_ids_return_nothing(
        self, knowledge_graph: PostgresKnowledgeGraph, kg_world: World
    ) -> None:
        assert await knowledge_graph.get_connections("Person", str(uuid4())) == []
        assert await knowledge_graph.get_connections("Person", "person-123") == []
        assert await knowledge_graph.get_connections("Person", "") == []
        assert await knowledge_graph.get_connections("Legacy", "nope") == []

    @pytest.mark.asyncio
    async def test_disputed_entity_is_excluded_with_its_claims(
        self,
        knowledge_graph: PostgresKnowledgeGraph,
        kg_world: World,
        db_session: AsyncSession,
    ) -> None:
        identity = await find_claim(db_session, "is_a", "Aunt Rose")
        await k.dispute_claim(db_session, identity.id, kg_world.owner.id)

        rows = await knowledge_graph.get_connections(
            "Person", str(kg_world.legacy.person_id), depth=2
        )

        assert not _by(rows, "name", "Aunt Rose")
        # Her relationship claim goes with her, though other people remain.
        social = await knowledge_graph.get_connections(
            "Person",
            str(kg_world.legacy.person_id),
            rel_types=["FAMILY_OF"],
            depth=2,
        )
        assert social == []
        assert _by(rows, "name", "Chicago")

    @pytest.mark.asyncio
    async def test_disputed_relationship_claim_is_excluded(
        self,
        knowledge_graph: PostgresKnowledgeGraph,
        kg_world: World,
        db_session: AsyncSession,
    ) -> None:
        family = await find_claim(db_session, "family_of", "Aunt Rose")
        await k.dispute_claim(db_session, family.id, kg_world.owner.id)

        rows = await knowledge_graph.get_connections(
            "Person",
            str(kg_world.legacy.person_id),
            rel_types=["FAMILY_OF"],
            depth=1,
        )
        assert rows == []

    @pytest.mark.asyncio
    async def test_confirmed_claim_still_counts_after_withdrawn_dispute(
        self,
        knowledge_graph: PostgresKnowledgeGraph,
        kg_world: World,
        db_session: AsyncSession,
    ) -> None:
        family = await find_claim(db_session, "family_of", "Aunt Rose")
        await k.dispute_claim(db_session, family.id, kg_world.owner.id)
        await k.withdraw_claim_vote(db_session, family.id, kg_world.owner.id)

        rows = await knowledge_graph.get_connections(
            "Person", str(kg_world.legacy.person_id), rel_types=["FAMILY_OF"]
        )
        assert [r["name"] for r in rows] == ["Aunt Rose"]

    @pytest.mark.asyncio
    async def test_claim_without_evidence_is_not_returned(
        self,
        knowledge_graph: PostgresKnowledgeGraph,
        kg_world: World,
        db_session: AsyncSession,
    ) -> None:
        # A marked claim survives losing its stories but must not be read.
        family = await find_claim(db_session, "family_of", "Aunt Rose")
        await k.confirm_claim(db_session, family.id, kg_world.owner.id)
        for story in (
            kg_world.chicago_story,
            kg_world.springfield_story,
            kg_world.personal_story,
        ):
            await k.replace_story_knowledge(
                db_session,
                story_id=story.id,
                legacy_id=kg_world.legacy.id,
                knowledge=k.StoryKnowledge(entities=[]),
            )

        rows = await knowledge_graph.get_connections(
            "Person", str(kg_world.legacy.person_id), rel_types=["FAMILY_OF"]
        )
        assert rows == []


class TestLegacyConnections:
    @pytest.mark.asyncio
    async def test_linked_legacy_stories_come_back_in_both_directions(
        self, knowledge_graph: PostgresKnowledgeGraph, kg_world: World
    ) -> None:
        forward = await knowledge_graph.get_connections(
            "Legacy", str(kg_world.legacy.id), rel_types=["LINKED_TO"], depth=1
        )
        assert forward == [
            {
                "node_id": str(kg_world.linked_story.id),
                "label": "Story",
                "relationship": "LINKED_TO",
                "hop": 1,
                "story_id": str(kg_world.linked_story.id),
                "legacy_id": str(kg_world.other_legacy.id),
            }
        ]

        backward = await knowledge_graph.get_connections(
            "Legacy", str(kg_world.other_legacy.id), rel_types=["LINKED_TO"]
        )
        assert _story_ids(backward) == {
            str(s.id)
            for s in (
                kg_world.chicago_story,
                kg_world.springfield_story,
                kg_world.member_story,
                kg_world.personal_story,
            )
        }

    @pytest.mark.asyncio
    async def test_other_relationship_filters_exclude_links(
        self, knowledge_graph: PostgresKnowledgeGraph, kg_world: World
    ) -> None:
        assert (
            await knowledge_graph.get_connections(
                "Legacy", str(kg_world.legacy.id), rel_types=["KNEW"]
            )
            == []
        )

    @pytest.mark.asyncio
    async def test_inactive_links_are_ignored(
        self,
        knowledge_graph: PostgresKnowledgeGraph,
        kg_world: World,
        db_session: AsyncSession,
    ) -> None:
        from sqlalchemy import update

        from app.models.legacy_link import LegacyLink

        await db_session.execute(update(LegacyLink).values(status="revoked"))
        await db_session.commit()

        assert (
            await knowledge_graph.get_connections(
                "Legacy", str(kg_world.legacy.id), rel_types=["LINKED_TO"]
            )
            == []
        )


class TestRelatedStories:
    @pytest.mark.asyncio
    async def test_for_an_entity_returns_the_stories_naming_it(
        self,
        knowledge_graph: PostgresKnowledgeGraph,
        kg_world: World,
        db_session: AsyncSession,
    ) -> None:
        rose = await _node_id(db_session, "Aunt Rose")

        rows = await knowledge_graph.get_related_stories(str(rose))

        assert {r["story_id"] for r in rows} == {
            str(kg_world.chicago_story.id),
            str(kg_world.springfield_story.id),
            str(kg_world.personal_story.id),
        }
        for r in rows:
            assert set(r) == {
                "node_id",
                "label",
                "story_id",
                "legacy_id",
                "relationship",
                "hop",
            }
            assert r["legacy_id"] == str(kg_world.legacy.id)
            assert r["label"] == "Story"
        roles = {r["story_id"]: r["relationship"] for r in rows}
        assert roles[str(kg_world.chicago_story.id)] == "WRITTEN_ABOUT"
        assert roles[str(kg_world.springfield_story.id)] == "MENTIONS"

    @pytest.mark.asyncio
    async def test_for_a_member_returns_their_stories(
        self, knowledge_graph: PostgresKnowledgeGraph, kg_world: World
    ) -> None:
        rows = await knowledge_graph.get_related_stories(str(kg_world.member.id))
        assert [r["story_id"] for r in rows] == [str(kg_world.member_story.id)]
        assert rows[0]["relationship"] == "AUTHORED_BY"

    @pytest.mark.asyncio
    async def test_for_a_story_returns_stories_sharing_entities_or_author(
        self, knowledge_graph: PostgresKnowledgeGraph, kg_world: World
    ) -> None:
        rows = await knowledge_graph.get_related_stories(str(kg_world.chicago_story.id))

        ids = [r["story_id"] for r in rows]
        assert str(kg_world.chicago_story.id) not in ids
        assert set(ids) == {
            str(kg_world.springfield_story.id),
            str(kg_world.personal_story.id),
        }
        # Shared entity and shared author both count, so these rank together
        # ahead of nothing else; hop is 2 (story -> entity -> story).
        assert all(r["hop"] == 2 for r in rows)

    @pytest.mark.asyncio
    async def test_limit_is_applied(
        self, knowledge_graph: PostgresKnowledgeGraph, kg_world: World
    ) -> None:
        rows = await knowledge_graph.get_related_stories(
            str(kg_world.chicago_story.id), limit=1
        )
        assert len(rows) == 1

    @pytest.mark.asyncio
    async def test_unknown_ids_return_nothing(
        self, knowledge_graph: PostgresKnowledgeGraph, kg_world: World
    ) -> None:
        assert await knowledge_graph.get_related_stories(str(uuid4())) == []
        assert await knowledge_graph.get_related_stories("not-a-uuid") == []
        assert await knowledge_graph.get_related_stories("") == []

    @pytest.mark.asyncio
    async def test_disputed_entity_relates_nothing(
        self,
        knowledge_graph: PostgresKnowledgeGraph,
        kg_world: World,
        db_session: AsyncSession,
    ) -> None:
        rose = await _node_id(db_session, "Aunt Rose")
        identity = await find_claim(db_session, "is_a", "Aunt Rose")
        await k.dispute_claim(db_session, identity.id, kg_world.owner.id)

        assert await knowledge_graph.get_related_stories(str(rose)) == []
        # And stories no longer relate to each other through her.
        via_story = await knowledge_graph.get_related_stories(
            str(kg_world.chicago_story.id)
        )
        assert {r["relationship"] for r in via_story} == {"AUTHORED_BY"}
