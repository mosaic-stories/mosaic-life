"""Tests for GraphTraversalService."""

from __future__ import annotations

import pytest
from unittest.mock import AsyncMock

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.knowledge_graph import KnowledgeGraph, PostgresKnowledgeGraph
from app.config.personas import TraversalConfig
from app.models.legacy_link import LegacyLink
from app.services import knowledge as k
from app.services.graph_traversal import GraphResult, GraphTraversalService
from app.services.intent_analyzer import QueryIntent
from tests.kg_support import World, find_claim


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_intent(
    intent: str,
    people: list[str] | None = None,
    places: list[str] | None = None,
    time_periods: list[str] | None = None,
    events: list[str] | None = None,
    objects: list[str] | None = None,
    confidence: float = 0.9,
) -> QueryIntent:
    """Build a QueryIntent with optional entity lists."""
    return QueryIntent(
        intent=intent,
        entities={
            "people": people or [],
            "places": places or [],
            "time_periods": time_periods or [],
            "events": events or [],
            "objects": objects or [],
        },
        confidence=confidence,
    )


def _make_graph_adapter(
    connections: list[dict[str, object]] | None = None,
    related_stories: list[dict[str, object]] | None = None,
) -> AsyncMock:
    """Build a mock KnowledgeGraph with preconfigured return values."""
    adapter = AsyncMock(spec=KnowledgeGraph)
    adapter.get_connections = AsyncMock(return_value=connections or [])
    adapter.get_related_stories = AsyncMock(return_value=related_stories or [])
    adapter.health_check = AsyncMock(return_value=True)
    return adapter


def _default_traversal_config(**overrides: object) -> TraversalConfig:
    """Return a TraversalConfig with optional field overrides."""
    cfg = TraversalConfig(
        max_hops=1,
        relationship_weights={
            "FAMILY_OF": 1.0,
            "KNEW": 0.7,
            "WORKED_WITH": 0.8,
            "FRIENDS_WITH": 0.6,
        },
        max_graph_results=15,
        include_cross_legacy=True,
        temporal_range="full",
    )
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return cfg


# ---------------------------------------------------------------------------
# GraphResult dataclass tests
# ---------------------------------------------------------------------------


class TestGraphResult:
    """Tests for the GraphResult dataclass."""

    def test_create_with_all_fields(self) -> None:
        result = GraphResult(
            story_id="story-abc",
            source_legacy_id="legacy-123",
            relevance_score=0.85,
            source_type="FAMILY_OF",
            hop_distance=1,
        )
        assert result.story_id == "story-abc"
        assert result.source_legacy_id == "legacy-123"
        assert result.relevance_score == 0.85
        assert result.source_type == "FAMILY_OF"
        assert result.hop_distance == 1

    def test_create_with_2_hop_distance(self) -> None:
        result = GraphResult(
            story_id="story-xyz",
            source_legacy_id="legacy-456",
            relevance_score=0.42,
            source_type="KNEW",
            hop_distance=2,
        )
        assert result.hop_distance == 2

    def test_create_with_zero_relevance_score(self) -> None:
        result = GraphResult(
            story_id="story-000",
            source_legacy_id="legacy-000",
            relevance_score=0.0,
            source_type="general",
            hop_distance=1,
        )
        assert result.relevance_score == 0.0

    def test_fields_are_stored_correctly(self) -> None:
        result = GraphResult(
            story_id="s1",
            source_legacy_id="l1",
            relevance_score=1.0,
            source_type="FRIENDS_WITH",
            hop_distance=1,
        )
        assert result.source_type == "FRIENDS_WITH"
        assert result.source_legacy_id == "l1"


# ---------------------------------------------------------------------------
# GraphTraversalService tests
# ---------------------------------------------------------------------------


class TestGraphTraversalServiceRelational:
    """Tests for relational intent traversal."""

    @pytest.mark.asyncio
    async def test_relational_calls_get_connections_with_person_rel_types(
        self,
    ) -> None:
        """Relational traversal should call get_connections with social rel_types."""
        adapter = _make_graph_adapter(connections=[])
        service = GraphTraversalService()
        intent = _make_intent("relational")
        config = _default_traversal_config()

        await service.traverse(
            graph_adapter=adapter,
            intent=intent,
            person_id="person-1",
            legacy_id="legacy-1",
            traversal_config=config,
        )

        adapter.get_connections.assert_called_once()
        call_kwargs = adapter.get_connections.call_args
        assert call_kwargs.kwargs["label"] == "Person"
        assert call_kwargs.kwargs["node_id"] == "person-1"
        rel_types = call_kwargs.kwargs["rel_types"]
        assert "FAMILY_OF" in rel_types
        assert "KNEW" in rel_types
        assert "WORKED_WITH" in rel_types
        assert "FRIENDS_WITH" in rel_types

    @pytest.mark.asyncio
    async def test_relational_uses_max_hops_from_config(self) -> None:
        """Relational traversal should use max_hops from traversal_config."""
        adapter = _make_graph_adapter(connections=[])
        service = GraphTraversalService()
        intent = _make_intent("relational")
        config = _default_traversal_config(max_hops=2)

        await service.traverse(
            graph_adapter=adapter,
            intent=intent,
            person_id="person-1",
            legacy_id="legacy-1",
            traversal_config=config,
        )

        call_kwargs = adapter.get_connections.call_args
        assert call_kwargs.kwargs["depth"] == 2


class TestGraphTraversalServiceTemporal:
    """Tests for temporal intent traversal."""

    @pytest.mark.asyncio
    async def test_temporal_calls_get_connections(self) -> None:
        """Temporal traversal should call get_connections for the person."""
        adapter = _make_graph_adapter(connections=[])
        service = GraphTraversalService()
        intent = _make_intent("temporal", time_periods=["1970s"])
        config = _default_traversal_config()

        await service.traverse(
            graph_adapter=adapter,
            intent=intent,
            person_id="person-1",
            legacy_id="legacy-1",
            traversal_config=config,
        )

        adapter.get_connections.assert_called_once()
        call_kwargs = adapter.get_connections.call_args
        assert call_kwargs.kwargs["label"] == "Person"
        assert call_kwargs.kwargs["node_id"] == "person-1"

    @pytest.mark.asyncio
    async def test_temporal_uses_max_hops_from_config(self) -> None:
        """Temporal traversal should use max_hops from config."""
        adapter = _make_graph_adapter(connections=[])
        service = GraphTraversalService()
        intent = _make_intent("temporal", time_periods=["1980s"])
        config = _default_traversal_config(max_hops=2)

        await service.traverse(
            graph_adapter=adapter,
            intent=intent,
            person_id="person-1",
            legacy_id="legacy-1",
            traversal_config=config,
        )

        call_kwargs = adapter.get_connections.call_args
        assert call_kwargs.kwargs["depth"] == 2

    @pytest.mark.asyncio
    async def test_temporal_returns_list(self) -> None:
        """Temporal traversal should return a list (possibly empty)."""
        adapter = _make_graph_adapter(connections=[])
        service = GraphTraversalService()
        intent = _make_intent("temporal", time_periods=["1990s"])
        config = _default_traversal_config()

        results = await service.traverse(
            graph_adapter=adapter,
            intent=intent,
            person_id="person-1",
            legacy_id="legacy-1",
            traversal_config=config,
        )

        assert isinstance(results, list)


class TestGraphTraversalServiceSpatial:
    """Tests for spatial intent traversal."""

    @pytest.mark.asyncio
    async def test_spatial_calls_get_connections(self) -> None:
        """Spatial traversal should call get_connections for the person."""
        adapter = _make_graph_adapter(connections=[])
        service = GraphTraversalService()
        intent = _make_intent("spatial", places=["Chicago"])
        config = _default_traversal_config()

        await service.traverse(
            graph_adapter=adapter,
            intent=intent,
            person_id="person-1",
            legacy_id="legacy-1",
            traversal_config=config,
        )

        adapter.get_connections.assert_called_once()
        call_kwargs = adapter.get_connections.call_args
        assert call_kwargs.kwargs["label"] == "Person"
        assert call_kwargs.kwargs["node_id"] == "person-1"


class TestGraphTraversalServiceEntityFocused:
    """Tests for entity_focused intent traversal."""

    @pytest.mark.asyncio
    async def test_entity_focused_calls_get_connections(self) -> None:
        """Entity-focused traversal calls get_connections for the person."""
        adapter = _make_graph_adapter(connections=[])
        service = GraphTraversalService()
        intent = _make_intent("entity_focused", people=["Grandma Rose"])
        config = _default_traversal_config()

        await service.traverse(
            graph_adapter=adapter,
            intent=intent,
            person_id="person-1",
            legacy_id="legacy-1",
            traversal_config=config,
        )

        adapter.get_connections.assert_called_once()
        call_kwargs = adapter.get_connections.call_args
        assert call_kwargs.kwargs["label"] == "Person"
        assert call_kwargs.kwargs["node_id"] == "person-1"

    @pytest.mark.asyncio
    async def test_entity_focused_uses_max_hops(self) -> None:
        """Entity-focused traversal uses max_hops from config."""
        adapter = _make_graph_adapter(connections=[])
        service = GraphTraversalService()
        intent = _make_intent("entity_focused", people=["Someone"])
        config = _default_traversal_config(max_hops=3)

        await service.traverse(
            graph_adapter=adapter,
            intent=intent,
            person_id="person-1",
            legacy_id="legacy-1",
            traversal_config=config,
        )

        call_kwargs = adapter.get_connections.call_args
        assert call_kwargs.kwargs["depth"] == 3


class TestGraphTraversalServiceCrossLegacy:
    """Tests for cross_legacy intent traversal."""

    @pytest.mark.asyncio
    async def test_cross_legacy_calls_get_connections_on_legacy_node(
        self,
    ) -> None:
        """Cross-legacy traversal queries the Legacy node when enabled."""
        adapter = _make_graph_adapter(connections=[])
        service = GraphTraversalService()
        intent = _make_intent("cross_legacy")
        config = _default_traversal_config(include_cross_legacy=True)

        await service.traverse(
            graph_adapter=adapter,
            intent=intent,
            person_id="person-1",
            legacy_id="legacy-1",
            traversal_config=config,
        )

        # At least one call should be for the Legacy node
        calls = adapter.get_connections.call_args_list
        legacy_calls = [c for c in calls if c.kwargs.get("label") == "Legacy"]
        assert len(legacy_calls) >= 1
        assert legacy_calls[0].kwargs["node_id"] == "legacy-1"
        assert legacy_calls[0].kwargs["rel_types"] == ["LINKED_TO"]
        assert legacy_calls[0].kwargs["depth"] == 1

    @pytest.mark.asyncio
    async def test_cross_legacy_skipped_when_disabled(self) -> None:
        """Cross-legacy traversal is skipped when include_cross_legacy=False."""
        adapter = _make_graph_adapter(connections=[])
        service = GraphTraversalService()
        intent = _make_intent("cross_legacy")
        config = _default_traversal_config(include_cross_legacy=False)

        results = await service.traverse(
            graph_adapter=adapter,
            intent=intent,
            person_id="person-1",
            legacy_id="legacy-1",
            traversal_config=config,
        )

        calls = adapter.get_connections.call_args_list
        legacy_calls = [c for c in calls if c.kwargs.get("label") == "Legacy"]
        assert len(legacy_calls) == 0
        assert results == []


class TestGraphTraversalServiceGeneral:
    """Tests for general intent traversal."""

    @pytest.mark.asyncio
    async def test_general_calls_get_connections_with_depth_1(self) -> None:
        """General traversal does a simple 1-hop neighborhood query."""
        adapter = _make_graph_adapter(connections=[])
        service = GraphTraversalService()
        intent = _make_intent("general")
        config = _default_traversal_config(max_hops=3)  # max_hops should be ignored

        await service.traverse(
            graph_adapter=adapter,
            intent=intent,
            person_id="person-1",
            legacy_id="legacy-1",
            traversal_config=config,
        )

        adapter.get_connections.assert_called_once()
        call_kwargs = adapter.get_connections.call_args
        assert call_kwargs.kwargs["label"] == "Person"
        assert call_kwargs.kwargs["node_id"] == "person-1"
        assert call_kwargs.kwargs["depth"] == 1

    @pytest.mark.asyncio
    async def test_general_returns_empty_for_no_connections(self) -> None:
        """General traversal returns empty list when no connections found."""
        adapter = _make_graph_adapter(connections=[])
        service = GraphTraversalService()
        intent = _make_intent("general")
        config = _default_traversal_config()

        results = await service.traverse(
            graph_adapter=adapter,
            intent=intent,
            person_id="person-1",
            legacy_id="legacy-1",
            traversal_config=config,
        )

        assert results == []


class TestGraphTraversalResultCapping:
    """Tests for max_graph_results cap."""

    @pytest.mark.asyncio
    async def test_results_capped_at_max_graph_results(self) -> None:
        """Results should be capped at max_graph_results."""
        # Create many connections, each with a story
        many_connections = [
            {
                "node_id": f"story-{i}",
                "label": "Story",
                "relationship": "AUTHORED",
                "hop": 1,
                "story_id": f"story-{i}",
                "legacy_id": "legacy-1",
            }
            for i in range(30)
        ]
        adapter = _make_graph_adapter(connections=many_connections)
        service = GraphTraversalService()
        intent = _make_intent("general")
        config = _default_traversal_config(max_graph_results=5)

        results = await service.traverse(
            graph_adapter=adapter,
            intent=intent,
            person_id="person-1",
            legacy_id="legacy-1",
            traversal_config=config,
        )

        assert len(results) <= 5

    @pytest.mark.asyncio
    async def test_results_sorted_by_relevance_score_descending(self) -> None:
        """Results should be sorted by relevance_score in descending order."""
        # 3 connections with different relationship types (different weights)
        connections = [
            {
                "node_id": f"story-{i}",
                "label": "Story",
                "relationship": rel,
                "hop": 1,
                "story_id": f"story-{i}",
                "legacy_id": "legacy-1",
            }
            for i, rel in enumerate(["KNEW", "FAMILY_OF", "FRIENDS_WITH"])
        ]
        adapter = _make_graph_adapter(connections=connections)
        service = GraphTraversalService()
        intent = _make_intent("general")
        config = _default_traversal_config(
            relationship_weights={
                "FAMILY_OF": 1.0,
                "KNEW": 0.7,
                "FRIENDS_WITH": 0.6,
            }
        )

        results = await service.traverse(
            graph_adapter=adapter,
            intent=intent,
            person_id="person-1",
            legacy_id="legacy-1",
            traversal_config=config,
        )

        if len(results) >= 2:
            scores = [r.relevance_score for r in results]
            assert scores == sorted(scores, reverse=True), (
                "Results must be sorted by relevance_score descending"
            )

    @pytest.mark.asyncio
    async def test_results_capped_across_relational_intent(self) -> None:
        """Cap applies to relational traversal as well."""
        many_persons = [
            {
                "node_id": f"person-{i}",
                "label": "Person",
                "name": f"Person {i}",
                "relationship": "FAMILY_OF",
                "hop": 1,
            }
            for i in range(20)
        ]
        many_stories = [
            {
                "story_id": f"story-r-{i}",
                "legacy_id": "legacy-1",
                "relationship": "FAMILY_OF",
                "hop": 1,
            }
            for i in range(5)
        ]
        adapter = _make_graph_adapter(
            connections=many_persons,
            related_stories=many_stories,
        )
        service = GraphTraversalService()
        intent = _make_intent("relational")
        config = _default_traversal_config(max_graph_results=3)

        results = await service.traverse(
            graph_adapter=adapter,
            intent=intent,
            person_id="person-1",
            legacy_id="legacy-1",
            traversal_config=config,
        )

        assert len(results) <= 3


class TestGraphTraversalGracefulDegradation:
    """Tests for graceful degradation on graph adapter failures."""

    @pytest.mark.asyncio
    async def test_adapter_get_connections_failure_returns_empty_list(
        self,
    ) -> None:
        """Graph adapter get_connections failure returns empty list."""
        adapter = AsyncMock()
        adapter.get_connections = AsyncMock(side_effect=Exception("graph timeout"))
        adapter.get_related_stories = AsyncMock(return_value=[])
        service = GraphTraversalService()
        intent = _make_intent("general")
        config = _default_traversal_config()

        results = await service.traverse(
            graph_adapter=adapter,
            intent=intent,
            person_id="person-1",
            legacy_id="legacy-1",
            traversal_config=config,
        )

        assert results == []

    @pytest.mark.asyncio
    async def test_adapter_get_related_stories_failure_returns_empty_list(
        self,
    ) -> None:
        """Graph adapter get_related_stories failure returns empty list."""
        adapter = AsyncMock()
        adapter.get_connections = AsyncMock(
            return_value=[
                {
                    "node_id": "person-2",
                    "label": "Person",
                    "name": "Jane",
                    "relationship": "FAMILY_OF",
                    "hop": 1,
                }
            ]
        )
        adapter.get_related_stories = AsyncMock(
            side_effect=Exception("graph connection lost")
        )
        service = GraphTraversalService()
        intent = _make_intent("relational")
        config = _default_traversal_config()

        results = await service.traverse(
            graph_adapter=adapter,
            intent=intent,
            person_id="person-1",
            legacy_id="legacy-1",
            traversal_config=config,
        )

        assert results == []

    @pytest.mark.asyncio
    async def test_adapter_unexpected_error_returns_empty_list(self) -> None:
        """Any unexpected error returns empty list rather than raising."""
        adapter = AsyncMock()
        adapter.get_connections = AsyncMock(side_effect=RuntimeError("unexpected"))
        service = GraphTraversalService()
        intent = _make_intent("relational")
        config = _default_traversal_config()

        results = await service.traverse(
            graph_adapter=adapter,
            intent=intent,
            person_id="person-1",
            legacy_id="legacy-1",
            traversal_config=config,
        )

        assert results == []

    @pytest.mark.asyncio
    async def test_cross_legacy_adapter_failure_returns_empty_list(self) -> None:
        """Cross-legacy adapter failure returns empty list."""
        adapter = AsyncMock()
        adapter.get_connections = AsyncMock(side_effect=ConnectionError("Graph down"))
        service = GraphTraversalService()
        intent = _make_intent("cross_legacy")
        config = _default_traversal_config(include_cross_legacy=True)

        results = await service.traverse(
            graph_adapter=adapter,
            intent=intent,
            person_id="person-1",
            legacy_id="legacy-1",
            traversal_config=config,
        )

        assert results == []


class TestGraphTraversalScoringFormula:
    """Tests for the relevance scoring formula."""

    @pytest.mark.asyncio
    async def test_1_hop_has_higher_score_than_2_hop(self) -> None:
        """1-hop connections should score higher than 2-hop connections."""
        connection_1hop = {
            "node_id": "story-1hop",
            "label": "Story",
            "relationship": "FAMILY_OF",
            "hop": 1,
            "story_id": "story-1hop",
            "legacy_id": "legacy-1",
        }
        connection_2hop = {
            "node_id": "story-2hop",
            "label": "Story",
            "relationship": "FAMILY_OF",
            "hop": 2,
            "story_id": "story-2hop",
            "legacy_id": "legacy-1",
        }
        adapter = _make_graph_adapter(connections=[connection_1hop, connection_2hop])
        service = GraphTraversalService()
        intent = _make_intent("general")
        config = _default_traversal_config(
            relationship_weights={"FAMILY_OF": 1.0},
            max_hops=2,
        )

        results = await service.traverse(
            graph_adapter=adapter,
            intent=intent,
            person_id="person-1",
            legacy_id="legacy-1",
            traversal_config=config,
        )

        story_ids = {r.story_id: r for r in results}
        if "story-1hop" in story_ids and "story-2hop" in story_ids:
            assert (
                story_ids["story-1hop"].relevance_score
                > story_ids["story-2hop"].relevance_score
            )

    @pytest.mark.asyncio
    async def test_default_relationship_weight_used_when_not_in_config(
        self,
    ) -> None:
        """Default weight of 0.5 used for unknown relationship types."""
        connection = {
            "node_id": "story-unknown-rel",
            "label": "Story",
            "relationship": "UNKNOWN_REL",
            "hop": 1,
            "story_id": "story-unknown-rel",
            "legacy_id": "legacy-1",
        }
        adapter = _make_graph_adapter(connections=[connection])
        service = GraphTraversalService()
        intent = _make_intent("general")
        config = _default_traversal_config(relationship_weights={})

        results = await service.traverse(
            graph_adapter=adapter,
            intent=intent,
            person_id="person-1",
            legacy_id="legacy-1",
            traversal_config=config,
        )

        if results:
            # score = 1.0 (hop factor) * 0.5 (default weight) + 0.0 (no entity match)
            assert results[0].relevance_score == pytest.approx(0.5, abs=0.01)

    @pytest.mark.asyncio
    async def test_hop_distance_stored_in_result(self) -> None:
        """GraphResult should store the hop_distance from the connection."""
        connection_1 = {
            "node_id": "story-h1",
            "label": "Story",
            "relationship": "FAMILY_OF",
            "hop": 1,
            "story_id": "story-h1",
            "legacy_id": "legacy-1",
        }
        connection_2 = {
            "node_id": "story-h2",
            "label": "Story",
            "relationship": "FAMILY_OF",
            "hop": 2,
            "story_id": "story-h2",
            "legacy_id": "legacy-1",
        }
        adapter = _make_graph_adapter(connections=[connection_1, connection_2])
        service = GraphTraversalService()
        intent = _make_intent("general")
        config = _default_traversal_config(max_hops=2)

        results = await service.traverse(
            graph_adapter=adapter,
            intent=intent,
            person_id="person-1",
            legacy_id="legacy-1",
            traversal_config=config,
        )

        story_ids = {r.story_id: r for r in results}
        if "story-h1" in story_ids:
            assert story_ids["story-h1"].hop_distance == 1
        if "story-h2" in story_ids:
            assert story_ids["story-h2"].hop_distance == 2


# ---------------------------------------------------------------------------
# Database-backed contract tests: every strategy against seeded knowledge rows
# ---------------------------------------------------------------------------


async def _traverse(
    graph: PostgresKnowledgeGraph,
    world: World,
    intent: QueryIntent,
    config: TraversalConfig | None = None,
) -> list[GraphResult]:
    return await GraphTraversalService().traverse(
        graph_adapter=graph,
        intent=intent,
        person_id=str(world.legacy.person_id),
        legacy_id=str(world.legacy.id),
        traversal_config=config or _default_traversal_config(),
    )


def _ids(results: list[GraphResult]) -> set[str]:
    return {r.story_id for r in results}


class TestTraversalContract:
    """The fixtures the old adapter mocks stood for, as real rows in the database."""

    @pytest.mark.asyncio
    async def test_relational_finds_the_named_persons_stories(
        self, knowledge_graph: PostgresKnowledgeGraph, kg_world: World
    ) -> None:
        results = await _traverse(
            knowledge_graph,
            kg_world,
            _make_intent("relational", people=["Aunt Rose"]),
        )

        assert _ids(results) == {
            str(kg_world.chicago_story.id),
            str(kg_world.springfield_story.id),
            str(kg_world.personal_story.id),
        }
        for r in results:
            assert r.source_type == "FAMILY_OF"
            assert r.hop_distance == 1
            assert r.source_legacy_id == str(kg_world.legacy.id)
            # hop 1 * FAMILY_OF 1.0 + entity match bonus 0.2
            assert r.relevance_score == pytest.approx(1.2)

    @pytest.mark.asyncio
    async def test_relational_without_names_includes_members_and_ranks_by_weight(
        self, knowledge_graph: PostgresKnowledgeGraph, kg_world: World
    ) -> None:
        results = await _traverse(knowledge_graph, kg_world, _make_intent("relational"))

        by_story = {r.story_id: r for r in results}
        assert str(kg_world.member_story.id) in by_story
        assert by_story[str(kg_world.member_story.id)].source_type == "FRIENDS_WITH"
        assert by_story[str(kg_world.chicago_story.id)].source_type == "FAMILY_OF"
        scores = [r.relevance_score for r in results]
        assert scores == sorted(scores, reverse=True)
        assert (
            by_story[str(kg_world.chicago_story.id)].relevance_score
            > by_story[str(kg_world.member_story.id)].relevance_score
        )

    @pytest.mark.asyncio
    async def test_relational_entity_match_bonus_applied(
        self, knowledge_graph: PostgresKnowledgeGraph, kg_world: World
    ) -> None:
        named = await _traverse(
            knowledge_graph, kg_world, _make_intent("relational", people=["Aunt Rose"])
        )
        unnamed = await _traverse(knowledge_graph, kg_world, _make_intent("relational"))

        chicago = str(kg_world.chicago_story.id)
        score = {r.story_id: r.relevance_score for r in named}[chicago]
        base = {r.story_id: r.relevance_score for r in unnamed}[chicago]
        assert score > base

    @pytest.mark.asyncio
    async def test_temporal_matches_the_time_period(
        self, knowledge_graph: PostgresKnowledgeGraph, kg_world: World
    ) -> None:
        config = _default_traversal_config(max_hops=2)

        hit = await _traverse(
            knowledge_graph,
            kg_world,
            _make_intent("temporal", time_periods=["1970s"]),
            config,
        )
        miss = await _traverse(
            knowledge_graph,
            kg_world,
            _make_intent("temporal", time_periods=["1990s"]),
            config,
        )

        assert _ids(hit) == {str(kg_world.chicago_story.id)}
        assert hit[0].source_type == "REFERENCES"
        assert miss == []

    @pytest.mark.asyncio
    async def test_spatial_matches_the_place(
        self, knowledge_graph: PostgresKnowledgeGraph, kg_world: World
    ) -> None:
        config = _default_traversal_config(max_hops=2)

        chicago = await _traverse(
            knowledge_graph,
            kg_world,
            _make_intent("spatial", places=["Chicago"]),
            config,
        )
        tokyo = await _traverse(
            knowledge_graph, kg_world, _make_intent("spatial", places=["Tokyo"]), config
        )
        anywhere = await _traverse(
            knowledge_graph, kg_world, _make_intent("spatial"), config
        )

        assert _ids(chicago) == {str(kg_world.chicago_story.id)}
        assert chicago[0].source_type == "TOOK_PLACE_AT"
        assert tokyo == []
        assert _ids(anywhere) == {
            str(kg_world.chicago_story.id),
            str(kg_world.springfield_story.id),
        }

    @pytest.mark.asyncio
    async def test_entity_focused_one_hop_returns_the_legacys_stories(
        self, knowledge_graph: PostgresKnowledgeGraph, kg_world: World
    ) -> None:
        results = await _traverse(
            knowledge_graph,
            kg_world,
            _make_intent("entity_focused", people=["Aunt Rose"]),
        )

        assert _ids(results) == {
            str(kg_world.chicago_story.id),
            str(kg_world.springfield_story.id),
            str(kg_world.member_story.id),
            str(kg_world.personal_story.id),
        }
        assert {r.hop_distance for r in results} == {1}

    @pytest.mark.asyncio
    async def test_entity_focused_respects_max_hops_and_result_cap(
        self, knowledge_graph: PostgresKnowledgeGraph, kg_world: World
    ) -> None:
        results = await _traverse(
            knowledge_graph,
            kg_world,
            _make_intent("entity_focused", people=["Aunt Rose"]),
            _default_traversal_config(max_hops=2, max_graph_results=2),
        )
        assert len(results) == 2

    @pytest.mark.asyncio
    async def test_cross_legacy_returns_linked_legacy_stories(
        self, knowledge_graph: PostgresKnowledgeGraph, kg_world: World
    ) -> None:
        results = await _traverse(
            knowledge_graph, kg_world, _make_intent("cross_legacy")
        )

        assert [(r.story_id, r.source_legacy_id, r.source_type) for r in results] == [
            (
                str(kg_world.linked_story.id),
                str(kg_world.other_legacy.id),
                "LINKED_TO",
            )
        ]

    @pytest.mark.asyncio
    async def test_cross_legacy_off_or_unlinked_returns_nothing(
        self,
        knowledge_graph: PostgresKnowledgeGraph,
        kg_world: World,
        db_session: AsyncSession,
    ) -> None:
        intent = _make_intent("cross_legacy")
        off = await _traverse(
            knowledge_graph,
            kg_world,
            intent,
            _default_traversal_config(include_cross_legacy=False),
        )
        assert off == []

        await db_session.execute(update(LegacyLink).values(status="pending"))
        await db_session.commit()
        assert await _traverse(knowledge_graph, kg_world, intent) == []

    @pytest.mark.asyncio
    async def test_general_returns_one_hop_neighbourhood(
        self, knowledge_graph: PostgresKnowledgeGraph, kg_world: World
    ) -> None:
        results = await _traverse(
            knowledge_graph,
            kg_world,
            _make_intent("general"),
            _default_traversal_config(max_hops=3),  # general ignores max_hops
        )

        assert _ids(results) == {
            str(kg_world.chicago_story.id),
            str(kg_world.springfield_story.id),
            str(kg_world.member_story.id),
            str(kg_world.personal_story.id),
        }
        assert {r.hop_distance for r in results} == {1}
        assert {r.source_type for r in results} == {"WRITTEN_ABOUT"}

    @pytest.mark.asyncio
    async def test_unknown_subject_degrades_to_empty(
        self, knowledge_graph: PostgresKnowledgeGraph, kg_world: World
    ) -> None:
        results = await GraphTraversalService().traverse(
            graph_adapter=knowledge_graph,
            intent=_make_intent("general"),
            person_id="person-123",
            legacy_id=str(kg_world.legacy.id),
            traversal_config=_default_traversal_config(),
        )
        assert results == []


class TestDisputedKnowledgeContributesNothing:
    @pytest.mark.asyncio
    async def test_disputed_relationship_drops_the_relational_result(
        self,
        knowledge_graph: PostgresKnowledgeGraph,
        kg_world: World,
        db_session: AsyncSession,
    ) -> None:
        family = await find_claim(db_session, "family_of", "Aunt Rose")
        await k.dispute_claim(db_session, family.id, kg_world.owner.id)

        results = await _traverse(
            knowledge_graph,
            kg_world,
            _make_intent("relational", people=["Aunt Rose"]),
        )
        assert results == []

    @pytest.mark.asyncio
    async def test_disputed_place_drops_the_spatial_result(
        self,
        knowledge_graph: PostgresKnowledgeGraph,
        kg_world: World,
        db_session: AsyncSession,
    ) -> None:
        identity = await find_claim(db_session, "is_a", "Chicago")
        await k.dispute_claim(db_session, identity.id, kg_world.owner.id)

        results = await _traverse(
            knowledge_graph,
            kg_world,
            _make_intent("spatial", places=["Chicago"]),
            _default_traversal_config(max_hops=2),
        )
        assert results == []

    @pytest.mark.asyncio
    async def test_disputed_event_drops_the_temporal_result(
        self,
        knowledge_graph: PostgresKnowledgeGraph,
        kg_world: World,
        db_session: AsyncSession,
    ) -> None:
        identity = await find_claim(db_session, "is_a", "The Great Flood")
        await k.dispute_claim(db_session, identity.id, kg_world.owner.id)

        results = await _traverse(
            knowledge_graph,
            kg_world,
            _make_intent("temporal", time_periods=["1970s"]),
            _default_traversal_config(max_hops=2),
        )
        assert results == []

    @pytest.mark.asyncio
    async def test_disputed_person_contributes_to_no_strategy(
        self,
        knowledge_graph: PostgresKnowledgeGraph,
        kg_world: World,
        db_session: AsyncSession,
    ) -> None:
        identity = await find_claim(db_session, "is_a", "Aunt Rose")
        await k.dispute_claim(db_session, identity.id, kg_world.owner.id)
        config = _default_traversal_config(max_hops=2)

        relational = await _traverse(
            knowledge_graph,
            kg_world,
            _make_intent("relational", people=["Aunt Rose"]),
            config,
        )
        entity_focused = await _traverse(
            knowledge_graph,
            kg_world,
            _make_intent("entity_focused", people=["Aunt Rose"]),
            config,
        )

        assert relational == []
        # Stories still belong to the legacy, but nothing arrives through her.
        assert not any(r.source_type == "MENTIONS" for r in entity_focused)
        personal = [
            r.source_type
            for r in entity_focused
            if r.story_id == str(kg_world.personal_story.id)
        ]
        assert personal == ["WRITTEN_ABOUT"]

    @pytest.mark.asyncio
    async def test_dispute_then_withdraw_restores_the_result(
        self,
        knowledge_graph: PostgresKnowledgeGraph,
        kg_world: World,
        db_session: AsyncSession,
    ) -> None:
        identity = await find_claim(db_session, "is_a", "Chicago")
        await k.dispute_claim(db_session, identity.id, kg_world.owner.id)
        await k.withdraw_claim_vote(db_session, identity.id, kg_world.owner.id)

        results = await _traverse(
            knowledge_graph,
            kg_world,
            _make_intent("spatial", places=["Chicago"]),
            _default_traversal_config(max_hops=2),
        )
        assert _ids(results) == {str(kg_world.chicago_story.id)}
