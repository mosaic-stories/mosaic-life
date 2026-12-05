"""Read-only knowledge graph interface and its PostgreSQL implementation.

``KnowledgeGraph`` replaces the old graph database adapter for AI-context
traversal (design D2 of the ``knowledge-layer-postgres`` change). It holds the
two reads ``GraphTraversalService`` uses plus a health check. Writes go through
``app/services/knowledge.py``, never through this seam.

``PostgresKnowledgeGraph`` answers both reads from the ``kg_edges`` view and
returns the flat connection and story dictionaries ``GraphTraversalService``
consumes:

* connection: ``node_id``, ``label``, ``relationship``, ``hop``, ``legacy_id``
  and, depending on the vertex, ``name``, ``period`` and ``story_id``;
* related story: ``node_id``, ``label`` (``"Story"``), ``story_id``,
  ``legacy_id``, ``relationship`` and ``hop``.

Relationship names are the logical, upper-case names the traversal weights are
configured with (``FAMILY_OF``, ``WRITTEN_ABOUT``, ``LINKED_TO``...).

Visibility is not decided here. Callers post-filter story ids through
``GraphAccessFilter`` exactly as before. This layer only drops knowledge that
members have disputed (a disputed claim, or every claim of an entity whose
existence is disputed) and claims that have lost all their evidence.
"""

from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from opentelemetry import trace
from sqlalchemy import (
    Column,
    Float,
    MetaData,
    String,
    Table,
    Text,
    and_,
    or_,
    select,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..database import get_async_session_factory
from ..models.knowledge_graph import KgClaimEvidence, KgNode
from ..models.user import User
from ..observability.metrics import KNOWLEDGE_READ_DURATION
from ..services.graph_sync import categorize_relationship

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.knowledge_graph")


class KnowledgeGraph(ABC):
    """Read-only view of the gathered knowledge, shaped for graph traversal."""

    @abstractmethod
    async def get_connections(
        self,
        label: str,
        node_id: str,
        rel_types: list[str] | None = None,
        depth: int = 1,
    ) -> list[dict[str, object]]:
        """Find vertices connected to *node_id* within *depth* hops.

        ``label`` is ``"Legacy"`` for linked-legacy traversal; any other label
        names an entity (``node_id`` is an entity id, or the legacy subject's
        person id). ``rel_types`` restricts the edges followed.
        """
        ...

    @abstractmethod
    async def get_related_stories(
        self,
        story_id: str,
        limit: int = 10,
    ) -> list[dict[str, object]]:
        """Find stories related to a story, entity or member id."""
        ...

    @abstractmethod
    async def health_check(self) -> bool:
        """Return True if the knowledge store is reachable."""
        ...


# ---------------------------------------------------------------------------
# kg_edges (view created by Alembic revision 7d3e9a41c0b2)
# ---------------------------------------------------------------------------

# A standalone MetaData so ``Base.metadata.create_all`` never tries to create it.
_EDGES = Table(
    "kg_edges",
    MetaData(),
    Column("legacy_id", PG_UUID(as_uuid=True)),
    Column("src_kind", String),
    Column("src_id", PG_UUID(as_uuid=True)),
    Column("dst_kind", String),
    Column("dst_id", PG_UUID(as_uuid=True)),
    Column("edge_type", String),
    Column("qualifier", Text),
    Column("claim_id", PG_UUID(as_uuid=True)),
    Column("status", String),
    Column("confidence", Float),
)
_E = _EDGES.c

# Evidence role -> the edge name the old graph used for the same relationship.
_ROLE_RELATIONSHIP = {
    "about": "WRITTEN_ABOUT",
    "mentions": "MENTIONS",
    "set_at": "TOOK_PLACE_AT",
    "references": "REFERENCES",
}
_NODE_LABEL = {
    "person": "Person",
    "place": "Place",
    "event": "Event",
    "object": "Object",
}
# Edge types that are not part of entity traversal (handled separately).
_NON_ENTITY_EDGES = ("authored", "linked_to")

MAX_DEPTH = 3
_MAX_LINKED_STORIES = 200

# A vertex is (kind, id); kind is node | story | user | person.
Vertex = tuple[str, UUID]


@dataclass(frozen=True)
class _Edge:
    a: Vertex
    b: Vertex
    relationship: str
    # Story-to-entity evidence edges carry the story and entity separately.
    story: UUID | None = None
    entity: UUID | None = None


@dataclass
class _Subject:
    node: KgNode
    legacy_id: UUID
    # persons.id of the legacy subject; kg_edges member rows point at it.
    person_id: UUID


@dataclass
class _Walk:
    dist: dict[Vertex, int] = field(default_factory=dict)
    via: dict[Vertex, str] = field(default_factory=dict)
    story_edges: list[_Edge] = field(default_factory=list)


def _parse_uuid(value: str) -> UUID | None:
    try:
        return UUID(str(value))
    except (ValueError, AttributeError, TypeError):  # fmt: skip
        return None


def _live_edges(legacy_ids: Collection[UUID]) -> Any:
    """Row filter: right legacies, not disputed, claims still evidenced."""
    has_evidence = (
        select(KgClaimEvidence.id).where(KgClaimEvidence.claim_id == _E.claim_id)
    ).exists()
    return and_(
        _E.legacy_id.in_(legacy_ids),
        or_(_E.status.is_(None), _E.status != "disputed"),
        # Entity-to-entity claims need at least one evidence row.
        or_(_E.src_kind != "node", has_evidence),
    )


class PostgresKnowledgeGraph(KnowledgeGraph):
    """``KnowledgeGraph`` over the ``kg_edges`` view."""

    def __init__(
        self, session_factory: async_sessionmaker[AsyncSession] | None = None
    ) -> None:
        self._session_factory = session_factory

    def _session(self) -> AsyncSession:
        factory = self._session_factory or get_async_session_factory()
        return factory()

    # ------------------------------------------------------------------
    # Public reads
    # ------------------------------------------------------------------

    async def get_connections(
        self,
        label: str,
        node_id: str,
        rel_types: list[str] | None = None,
        depth: int = 1,
    ) -> list[dict[str, object]]:
        with tracer.start_as_current_span("knowledge.graph.connections") as span:
            span.set_attribute("label", label)
            span.set_attribute("node_id", node_id)
            span.set_attribute("depth", depth)
            started = time.perf_counter()
            try:
                wanted = {r.upper() for r in rel_types} if rel_types else None
                async with self._session() as db:
                    if label == "Legacy":
                        rows = await self._legacy_connections(db, node_id, wanted)
                    else:
                        rows = await self._entity_connections(
                            db, node_id, wanted, max(1, min(depth, MAX_DEPTH))
                        )
            finally:
                KNOWLEDGE_READ_DURATION.labels(operation="connections").observe(
                    time.perf_counter() - started
                )
            span.set_attribute("result_count", len(rows))
            return rows

    async def get_related_stories(
        self,
        story_id: str,
        limit: int = 10,
    ) -> list[dict[str, object]]:
        with tracer.start_as_current_span("knowledge.graph.related_stories") as span:
            span.set_attribute("story_id", story_id)
            started = time.perf_counter()
            try:
                async with self._session() as db:
                    rows = await self._related_stories(db, story_id, limit)
            finally:
                KNOWLEDGE_READ_DURATION.labels(operation="related_stories").observe(
                    time.perf_counter() - started
                )
            span.set_attribute("result_count", len(rows))
            return rows

    async def health_check(self) -> bool:
        try:
            async with self._session() as db:
                await db.execute(select(_E.legacy_id).limit(1))
            return True
        except Exception:
            logger.warning("knowledge_graph.health_check_failed", exc_info=True)
            return False

    # ------------------------------------------------------------------
    # Shared helpers
    # ------------------------------------------------------------------

    async def _disputed_nodes(
        self, db: AsyncSession, legacy_ids: Collection[UUID]
    ) -> set[UUID]:
        """Entities whose existence (identity claim) is disputed."""
        rows = await db.execute(
            select(_E.dst_id)
            .where(
                _E.legacy_id.in_(legacy_ids),
                _E.src_kind == "story",
                _E.status == "disputed",
            )
            .distinct()
        )
        return {r[0] for r in rows}

    async def _legacy_story_ids(
        self, db: AsyncSession, legacy_id: UUID, limit: int | None = None
    ) -> list[UUID]:
        """Stories attached to a legacy (authorship rows of the view)."""
        stmt = (
            select(_E.dst_id)
            .where(_E.legacy_id == legacy_id, _E.edge_type == "authored")
            .distinct()
            .order_by(_E.dst_id)
        )
        if limit is not None:
            stmt = stmt.limit(limit)
        return [r[0] for r in await db.execute(stmt)]

    async def _find_node(self, db: AsyncSession, node_id: str) -> KgNode | None:
        """Resolve an entity id (or the legacy subject's person id) to a node."""
        uid = _parse_uuid(node_id)
        if uid is None:
            return None
        node = await db.get(KgNode, uid)
        if node is None:
            node = (
                await db.execute(
                    select(KgNode)
                    .where(KgNode.person_id == uid, KgNode.merged_into_id.is_(None))
                    .order_by(KgNode.created_at, KgNode.id)
                    .limit(1)
                )
            ).scalar_one_or_none()
        # Follow merge redirects left behind by entity merges.
        hops = 0
        while node is not None and node.merged_into_id is not None and hops < 5:
            node = await db.get(KgNode, node.merged_into_id)
            hops += 1
        return node

    async def _subject_of(self, db: AsyncSession, legacy_id: UUID) -> _Subject | None:
        node = (
            await db.execute(
                select(KgNode).where(
                    KgNode.legacy_id == legacy_id,
                    KgNode.person_id.is_not(None),
                    KgNode.merged_into_id.is_(None),
                )
            )
        ).scalar_one_or_none()
        if node is None or node.person_id is None:
            return None
        return _Subject(node=node, legacy_id=legacy_id, person_id=node.person_id)

    @staticmethod
    def _to_edge(row: Any, subject: _Subject | None) -> _Edge | None:
        """Translate one ``kg_edges`` row into a traversal edge."""
        edge_type: str = row.edge_type
        a: Vertex = (row.src_kind, row.src_id)
        b: Vertex = (row.dst_kind, row.dst_id)
        if row.dst_kind == "person":
            # Member rows point at the subject's persons.id; use the entity.
            if subject is None or row.dst_id != subject.person_id:
                return None
            b = ("node", subject.node.id)
        if row.src_kind == "node" and row.dst_kind == "node":
            return _Edge(a, b, edge_type.upper())
        if row.src_kind == "story" and row.dst_kind == "node":
            relationship = _ROLE_RELATIONSHIP.get(edge_type)
            if relationship is None:
                return None
            return _Edge(a, b, relationship, story=row.src_id, entity=row.dst_id)
        if edge_type == "declared_relationship":
            return _Edge(a, b, categorize_relationship(row.qualifier))
        return None

    # ------------------------------------------------------------------
    # Connections
    # ------------------------------------------------------------------

    async def _entity_connections(
        self,
        db: AsyncSession,
        node_id: str,
        wanted: set[str] | None,
        depth: int,
    ) -> list[dict[str, object]]:
        origin = await self._find_node(db, node_id)
        if origin is None:
            return []
        legacy_id = origin.legacy_id
        subject = await self._subject_of(db, legacy_id)
        disputed = await self._disputed_nodes(db, [legacy_id])
        if origin.id in disputed:
            return []

        start: Vertex = ("node", origin.id)
        walk = _Walk(dist={start: 0})
        frontier: set[Vertex] = {start}

        for hop in range(1, depth + 1):
            if not frontier:
                break
            edges = await self._incident_edges(
                db, legacy_id, frontier, subject, disputed, wanted
            )
            reached: set[Vertex] = set()
            for edge in edges:
                if edge.story is not None:
                    walk.story_edges.append(edge)
                for here, there in ((edge.a, edge.b), (edge.b, edge.a)):
                    if here in frontier and there not in walk.dist:
                        walk.dist[there] = hop
                        walk.via[there] = edge.relationship
                        reached.add(there)
            frontier = reached

        return await self._render_connections(db, legacy_id, start, walk)

    async def _incident_edges(
        self,
        db: AsyncSession,
        legacy_id: UUID,
        frontier: set[Vertex],
        subject: _Subject | None,
        disputed: set[UUID],
        wanted: set[str] | None,
    ) -> list[_Edge]:
        ids = {vid for _, vid in frontier}
        subject_in_frontier = (
            subject is not None and ("node", subject.node.id) in frontier
        )
        if subject_in_frontier and subject is not None:
            ids.add(subject.person_id)

        rows = await db.execute(
            select(_EDGES).where(
                _live_edges([legacy_id]),
                or_(_E.src_id.in_(ids), _E.dst_id.in_(ids)),
                _E.edge_type.not_in(_NON_ENTITY_EDGES),
            )
        )
        edges: list[_Edge] = []
        for row in rows:
            edge = self._to_edge(row, subject)
            if edge is None:
                continue
            if any(v[0] == "node" and v[1] in disputed for v in (edge.a, edge.b)):
                continue
            edges.append(edge)

        # The subject is declared by the app, so no evidence row ties stories
        # to it; every story attached to the legacy is about the subject.
        if subject_in_frontier and subject is not None:
            sv: Vertex = ("node", subject.node.id)
            for story_id in await self._legacy_story_ids(db, legacy_id):
                edges.append(_Edge(("story", story_id), sv, "WRITTEN_ABOUT"))

        if wanted is not None:
            edges = [e for e in edges if e.relationship in wanted]
        return edges

    async def _render_connections(
        self,
        db: AsyncSession,
        legacy_id: UUID,
        origin: Vertex,
        walk: _Walk,
    ) -> list[dict[str, object]]:
        node_ids = {vid for kind, vid in walk.dist if kind == "node"}
        user_ids = {vid for kind, vid in walk.dist if kind == "user"}
        nodes: dict[UUID, KgNode] = {}
        if node_ids:
            for n in (
                await db.execute(select(KgNode).where(KgNode.id.in_(node_ids)))
            ).scalars():
                nodes[n.id] = n
        users: dict[UUID, str] = {}
        if user_ids:
            users = {
                uid: name
                for uid, name in (
                    await db.execute(
                        select(User.id, User.name).where(User.id.in_(user_ids))
                    )
                ).all()
            }

        lid = str(legacy_id)

        def entity_dict(v: Vertex) -> dict[str, object] | None:
            kind, vid = v
            if kind == "node":
                node = nodes.get(vid)
                if node is None:
                    return None
                out: dict[str, object] = {
                    "node_id": str(vid),
                    "label": _NODE_LABEL.get(node.type, node.type.capitalize()),
                    "name": node.name,
                    "relationship": walk.via[v],
                    "hop": walk.dist[v],
                    "legacy_id": lid,
                }
                period = node.attrs.get("date") or node.attrs.get("period")
                if period:
                    out["period"] = str(period)
                return out
            if kind == "user":
                return {
                    "node_id": str(vid),
                    "label": "Person",
                    "name": users.get(vid, ""),
                    "relationship": walk.via[v],
                    "hop": walk.dist[v],
                    "legacy_id": lid,
                }
            return None

        stories: list[dict[str, object]] = []
        with_story: list[dict[str, object]] = []
        plain_entities: list[dict[str, object]] = []
        annotated: set[Vertex] = set()

        for edge in walk.story_edges:
            story_v: Vertex = ("story", edge.story) if edge.story else edge.a
            entity_v: Vertex = ("node", edge.entity) if edge.entity else edge.b
            if story_v not in walk.dist or entity_v not in walk.dist:
                continue
            if entity_v == origin:
                continue
            base = entity_dict(entity_v)
            if base is None or edge.story is None:
                continue
            base["relationship"] = edge.relationship
            base["story_id"] = str(edge.story)
            # The result is the story, so measure distance to the story.
            base["hop"] = walk.dist[story_v]
            with_story.append(base)
            annotated.add(entity_v)

        for v, hop in walk.dist.items():
            if v == origin:
                continue
            if v[0] == "story":
                stories.append(
                    {
                        "node_id": str(v[1]),
                        "label": "Story",
                        "relationship": walk.via[v],
                        "hop": hop,
                        "story_id": str(v[1]),
                        "legacy_id": lid,
                    }
                )
            elif v not in annotated:
                plain = entity_dict(v)
                if plain is not None:
                    plain_entities.append(plain)

        def order(d: dict[str, object]) -> tuple[int, str, str, str]:
            return (
                int(str(d["hop"])),
                str(d.get("story_id", "")),
                str(d.get("name", "")),
                str(d["node_id"]),
            )

        # Entity connections that carry a story come first: the traversal
        # keeps the first row per story, and those rows say why it matched.
        for group in (with_story, stories, plain_entities):
            group.sort(key=order)
        return with_story + stories + plain_entities

    async def _legacy_connections(
        self,
        db: AsyncSession,
        node_id: str,
        wanted: set[str] | None,
    ) -> list[dict[str, object]]:
        """Stories of the legacies linked to *node_id* (``LINKED_TO``)."""
        legacy_id = _parse_uuid(node_id)
        if legacy_id is None or (wanted is not None and "LINKED_TO" not in wanted):
            return []
        rows = await db.execute(
            select(_E.dst_id)
            .where(
                _E.legacy_id == legacy_id,
                _E.edge_type == "linked_to",
            )
            .distinct()
            .order_by(_E.dst_id)
        )
        out: list[dict[str, object]] = []
        for (target,) in rows.all():
            for story_id in await self._legacy_story_ids(
                db, target, limit=_MAX_LINKED_STORIES
            ):
                out.append(
                    {
                        "node_id": str(story_id),
                        "label": "Story",
                        "relationship": "LINKED_TO",
                        "hop": 1,
                        "story_id": str(story_id),
                        "legacy_id": str(target),
                    }
                )
        return out

    # ------------------------------------------------------------------
    # Related stories
    # ------------------------------------------------------------------

    async def _related_stories(
        self, db: AsyncSession, vertex_id: str, limit: int
    ) -> list[dict[str, object]]:
        vid = _parse_uuid(vertex_id)
        if vid is None or limit <= 0:
            return []

        # The id may be a story, an entity or a member; the view says which.
        touching = (
            await db.execute(
                select(_EDGES).where(or_(_E.src_id == vid, _E.dst_id == vid))
            )
        ).all()
        node = await self._find_node(db, vertex_id)
        if node is not None and node.id != vid:
            # Resolved from the subject's person id (or through a merge).
            vid = node.id
        scores: dict[tuple[UUID, UUID], tuple[int, str]] = {}

        def add(story: UUID, legacy: UUID, relationship: str, weight: int = 1) -> None:
            key = (story, legacy)
            count, rel = scores.get(key, (0, relationship))
            scores[key] = (count + weight, rel)

        is_story = any(
            (r.src_kind == "story" and r.src_id == vid)
            or (r.dst_kind == "story" and r.dst_id == vid)
            for r in touching
        )
        if is_story:
            await self._stories_near_story(db, vid, add)
        elif node is not None:
            await self._stories_of_node(db, node, add)
        else:
            await self._stories_of_member(db, vid, touching, add)

        ranked = sorted(
            scores.items(), key=lambda kv: (-kv[1][0], str(kv[0][0]), str(kv[0][1]))
        )
        out: list[dict[str, object]] = []
        seen: set[UUID] = set()
        for (story, legacy), (_count, relationship) in ranked:
            if story in seen or story == vid:
                continue
            seen.add(story)
            out.append(
                {
                    "node_id": str(story),
                    "label": "Story",
                    "story_id": str(story),
                    "legacy_id": str(legacy),
                    "relationship": relationship,
                    "hop": 2 if is_story else 1,
                }
            )
            if len(out) >= limit:
                break
        return out

    async def _stories_near_story(
        self,
        db: AsyncSession,
        story_id: UUID,
        add: Callable[..., None],
    ) -> None:
        """Stories sharing an entity, or an author, with *story_id*."""
        legacies = {
            r[0]
            for r in await db.execute(
                select(_E.legacy_id).where(
                    _E.dst_id == story_id, _E.edge_type == "authored"
                )
            )
        }
        legacies |= {
            r[0]
            for r in await db.execute(
                select(_E.legacy_id).where(
                    _E.src_id == story_id, _E.src_kind == "story"
                )
            )
        }
        if not legacies:
            return
        disputed = await self._disputed_nodes(db, legacies)

        mine = (
            await db.execute(
                select(_E.dst_id, _E.legacy_id).where(
                    _live_edges(legacies),
                    _E.src_kind == "story",
                    _E.src_id == story_id,
                )
            )
        ).all()
        entity_ids = {n for n, _ in mine if n not in disputed}
        if entity_ids:
            others = await db.execute(
                select(_E.src_id, _E.legacy_id, _E.edge_type).where(
                    _live_edges(legacies),
                    _E.src_kind == "story",
                    _E.dst_id.in_(entity_ids),
                    _E.src_id != story_id,
                )
            )
            for other, legacy, role in others:
                add(other, legacy, _ROLE_RELATIONSHIP.get(role, "MENTIONS"))

        authors = (
            await db.execute(
                select(_E.src_id, _E.legacy_id).where(
                    _E.legacy_id.in_(list(legacies)),
                    _E.edge_type == "authored",
                    _E.dst_id == story_id,
                )
            )
        ).all()
        for author, legacy in authors:
            siblings = await db.execute(
                select(_E.dst_id).where(
                    _E.legacy_id == legacy,
                    _E.edge_type == "authored",
                    _E.src_id == author,
                    _E.dst_id != story_id,
                )
            )
            for (other,) in siblings:
                add(other, legacy, "AUTHORED_BY")

    async def _stories_of_node(
        self, db: AsyncSession, node: KgNode, add: Callable[..., None]
    ) -> None:
        """Stories that evidence an entity (every legacy story for the subject)."""
        disputed = await self._disputed_nodes(db, [node.legacy_id])
        if node.id in disputed:
            return
        if node.person_id is not None:
            for story in await self._legacy_story_ids(db, node.legacy_id):
                add(story, node.legacy_id, "WRITTEN_ABOUT")
            return
        rows = await db.execute(
            select(_E.src_id, _E.legacy_id, _E.edge_type).where(
                _live_edges([node.legacy_id]),
                _E.src_kind == "story",
                _E.dst_id == node.id,
            )
        )
        for story, legacy, role in rows:
            add(story, legacy, _ROLE_RELATIONSHIP.get(role, "MENTIONS"))

    async def _stories_of_member(
        self,
        db: AsyncSession,
        user_id: UUID,
        touching: Iterable[Any],
        add: Callable[..., None],
    ) -> None:
        """Stories a member wrote in the legacies they declared a tie to."""
        legacies = {
            r.legacy_id
            for r in touching
            if r.src_kind == "user"
            and r.src_id == user_id
            and r.edge_type == "declared_relationship"
        }
        if not legacies:
            return
        rows = await db.execute(
            select(_E.dst_id, _E.legacy_id).where(
                _E.legacy_id.in_(legacies),
                _E.edge_type == "authored",
                _E.src_id == user_id,
            )
        )
        for story, legacy in rows:
            add(story, legacy, "AUTHORED_BY")
