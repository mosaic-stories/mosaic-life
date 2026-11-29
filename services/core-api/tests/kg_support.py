"""Shared support for tests that read the knowledge graph (``kg_edges`` view).

The unit-test database is in-memory SQLite, where the migration's PostgreSQL
view cannot be created verbatim. ``kg_edges_view_sql`` returns the migration's
own SQL (single source of truth), with the PostgreSQL-only type casts removed
for other dialects. Set ``TEST_DATABASE_URL`` to a throwaway PostgreSQL
database to run the same tests against the real thing.
"""

from __future__ import annotations

import importlib.util
import re
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.associations import StoryLegacy
from app.models.knowledge_graph import KgClaim, KgNode
from app.models.legacy import Legacy, LegacyMember
from app.models.legacy_link import LegacyLink
from app.models.relationship import Relationship
from app.models.story import Story
from app.models.user import User
from app.services import knowledge as k
from app.services.knowledge import EntityMention, RelationshipMention, StoryKnowledge

_MIGRATION = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "7d3e9a41c0b2_add_knowledge_graph_tables.py"
)


def kg_edges_view_sql(dialect: str) -> str:
    """The ``CREATE VIEW kg_edges`` statement for *dialect*."""
    spec = importlib.util.spec_from_file_location("_kg_edges_migration", _MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sql: str = module.KG_EDGES_VIEW
    if dialect == "postgresql":
        return sql
    return re.sub(r"::(?:text|uuid|double precision)", "", sql)


@dataclass
class World:
    """Seeded knowledge for one legacy, with the ids tests assert on."""

    legacy: Legacy
    other_legacy: Legacy
    owner: User
    member: User
    chicago_story: Story  # about Aunt Rose; set in Chicago; the 1970s flood
    springfield_story: Story  # mentions Aunt Rose; set in Springfield; a quilt
    member_story: Story  # written by the member, names nobody
    personal_story: Story  # the owner's personal story that mentions Aunt Rose
    linked_story: Story  # lives in the linked legacy


async def make_story(
    db: AsyncSession,
    author: User,
    legacy: Legacy,
    title: str,
    visibility: str = "private",
) -> Story:
    story = Story(
        author_id=author.id,
        title=title,
        content=f"{title} content",
        visibility=visibility,
    )
    db.add(story)
    await db.flush()
    db.add(StoryLegacy(story_id=story.id, legacy_id=legacy.id, role="primary"))
    await db.commit()
    return story


async def find_claim(db: AsyncSession, predicate: str, subject_name: str) -> KgClaim:
    """The claim with *predicate* whose subject entity is called *subject_name*."""
    return (
        await db.execute(
            select(KgClaim)
            .join(KgNode, KgNode.id == KgClaim.subject_node_id)
            .where(KgClaim.predicate == predicate, KgNode.name == subject_name)
        )
    ).scalar_one()


def _rose(role: str) -> EntityMention:
    return EntityMention(
        type="person",
        name="Aunt Rose",
        role=role,
        confidence=0.9,
        relationship=RelationshipMention("family_of", "mother's sister"),
    )


async def seed_world(
    db: AsyncSession,
    owner: User,
    member: User,
    legacy: Legacy,
    other_legacy: Legacy,
    *,
    link_status: str = "active",
) -> World:
    """Seed stories, extraction results, a member tie and a legacy link."""
    db.add(LegacyMember(legacy_id=legacy.id, user_id=member.id, role="advocate"))
    db.add(
        Relationship(
            owner_user_id=member.id,
            legacy_member_legacy_id=legacy.id,
            legacy_member_user_id=member.id,
            relationship_type="friend",
        )
    )
    await db.commit()

    chicago = await make_story(db, owner, legacy, "Summer in Chicago")
    springfield = await make_story(db, owner, legacy, "Springfield days")
    member_story = await make_story(db, member, legacy, "A neighbour's note")
    personal = await make_story(db, owner, legacy, "Private thoughts", "personal")
    linked = await make_story(db, owner, other_legacy, "Linked legacy story", "public")

    db.add(
        LegacyLink(
            person_id=legacy.person_id,
            requester_legacy_id=legacy.id,
            target_legacy_id=other_legacy.id,
            status=link_status,
            requested_by=owner.id,
        )
    )
    await db.commit()

    async def replace(story: Story, lid: UUID, *mentions: EntityMention) -> None:
        await k.replace_story_knowledge(
            db,
            story_id=story.id,
            legacy_id=lid,
            knowledge=StoryKnowledge(entities=mentions, model_id="test-model"),
        )

    await replace(
        chicago,
        legacy.id,
        _rose("about"),
        EntityMention("place", "Chicago", role="set_at", confidence=0.9),
        EntityMention(
            "event",
            "The Great Flood",
            role="references",
            confidence=0.9,
            attrs={"date": "1970s"},
        ),
    )
    await replace(
        springfield,
        legacy.id,
        _rose("mentions"),
        EntityMention("place", "Springfield", role="set_at", confidence=0.9),
        EntityMention("object", "Rose's quilt", role="references", confidence=0.9),
    )
    await replace(personal, legacy.id, _rose("mentions"))
    await replace(member_story, legacy.id)

    return World(
        legacy=legacy,
        other_legacy=other_legacy,
        owner=owner,
        member=member,
        chicago_story=chicago,
        springfield_story=springfield,
        member_story=member_story,
        personal_story=personal,
        linked_story=linked,
    )
