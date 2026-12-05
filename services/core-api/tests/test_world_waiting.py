"""World waiting read: counts, ordering, visibility and parity with the snapshot.

Covers the ``world-waiting`` spec of the ``overview-waiting-card`` change. The
parity tests hold the read to the snapshot: for the same caller, its count and
names are the non-subject entities whose identity claim is ``proposed`` in
``compute_world_view``.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from sqlalchemy import event, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.knowledge_graph import KgClaim
from app.models.legacy import Legacy, LegacyMember
from app.models.user import User
from app.observability.metrics import WORLD_WAITING_DURATION
from app.schemas.world import WorldWaiting
from app.services import knowledge as k
from app.services import world_snapshot as ws
from app.services import world_waiting as ww
from app.services.knowledge import EntityMention, StoryKnowledge
from app.services.knowledge_read import KnowledgeAccess, require_knowledge_access
from tests.kg_support import World, find_claim, make_story

pytestmark = pytest.mark.asyncio

# Later than any time the fixtures gather details at.
BASE = datetime(2040, 1, 1, 12, 0, tzinfo=UTC)


async def _access(db: AsyncSession, legacy: Legacy, user: User) -> KnowledgeAccess:
    return await require_knowledge_access(db, legacy_id=legacy.id, user_id=user.id)


async def _read(db: AsyncSession, legacy: Legacy, user: User) -> WorldWaiting:
    return await ww.read_waiting(db, await _access(db, legacy, user))


async def _gather(db: AsyncSession, story: Any, legacy: Legacy, *names: str) -> None:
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


async def _gathered_at(db: AsyncSession, name: str, minutes: int) -> datetime:
    """Set when the detail *name* was gathered; returns that time."""
    when = BASE + timedelta(minutes=minutes)
    claim = await find_claim(db, "is_a", name)
    await db.execute(
        update(KgClaim).where(KgClaim.id == claim.id).values(created_at=when)
    )
    await db.commit()
    return when


def _naive(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=None) if value else None


async def _snapshot_waiting(
    db: AsyncSession, access: KnowledgeAccess
) -> dict[UUID, str]:
    """Non-subject entities with a ``proposed`` identity claim, per the snapshot."""
    view = await ws.compute_world_view(db, access)
    subject = view.legacy.subject_node_id
    proposed = {
        c.subject_node_id
        for c in view.claims
        if c.predicate == k.IDENTITY_PREDICATE
        and c.status == "proposed"
        and c.subject_node_id != subject
    }
    return {n.id: n.name for n in view.nodes if n.id in proposed}


async def _assert_parity(
    db: AsyncSession, legacy: Legacy, user: User
) -> tuple[WorldWaiting, dict[UUID, str]]:
    access = await _access(db, legacy, user)
    expected = await _snapshot_waiting(db, access)
    waiting = await ww.read_waiting(db, access)
    assert waiting.details.count == len(expected)
    assert len(waiting.details.sample) == min(3, len(expected))
    for item in waiting.details.sample:
        assert expected[item.id] == item.name
    return waiting, expected


async def _add_member(db: AsyncSession, legacy: Legacy, user: User, role: str) -> None:
    db.add(LegacyMember(legacy_id=legacy.id, user_id=user.id, role=role))
    await db.commit()


class TestWaitingRead:
    async def test_reviewer_sees_count_newest_three_and_newest_time(
        self, db_session: AsyncSession, kg_world: World
    ) -> None:
        await _gathered_at(db_session, "Aunt Rose", 1)
        await _gathered_at(db_session, "The Great Flood", 2)
        await _gathered_at(db_session, "Chicago", 4)
        await _gathered_at(db_session, "Springfield", 4)  # ties with Chicago
        newest = await _gathered_at(db_session, "Rose's quilt", 5)

        waiting = await _read(db_session, kg_world.legacy, kg_world.member)

        assert waiting.viewer.role == "advocate"
        assert waiting.viewer.can_review is True
        assert waiting.details.count == 5
        assert [d.name for d in waiting.details.sample] == [
            "Rose's quilt",
            "Chicago",  # ties broken by name
            "Springfield",
        ]
        assert [d.type for d in waiting.details.sample] == ["object", "place", "place"]
        assert _naive(waiting.details.newest_at) == _naive(newest)

    async def test_everything_reviewed_is_zero_without_names_or_time(
        self, db_session: AsyncSession, kg_world: World
    ) -> None:
        for name in ("Aunt Rose", "Chicago", "The Great Flood", "Springfield"):
            claim = await find_claim(db_session, "is_a", name)
            await k.confirm_claim(db_session, claim.id, kg_world.member.id)
        quilt = await find_claim(db_session, "is_a", "Rose's quilt")
        await k.dispute_claim(db_session, quilt.id, kg_world.member.id)

        waiting = await _read(db_session, kg_world.legacy, kg_world.member)

        assert waiting.details.count == 0
        assert waiting.details.sample == []
        assert waiting.details.newest_at is None

    async def test_review_lowers_the_count_and_drops_the_name(
        self, db_session: AsyncSession, kg_world: World
    ) -> None:
        await _gathered_at(db_session, "Rose's quilt", 5)
        before = await _read(db_session, kg_world.legacy, kg_world.member)
        assert before.details.sample[0].name == "Rose's quilt"

        quilt = await find_claim(db_session, "is_a", "Rose's quilt")
        await k.confirm_claim(db_session, quilt.id, kg_world.member.id)

        after = await _read(db_session, kg_world.legacy, kg_world.member)
        assert after.details.count == before.details.count - 1
        assert "Rose's quilt" not in [d.name for d in after.details.sample]

    async def test_legacy_with_no_stories_is_zero(
        self, db_session: AsyncSession, kg_world: World
    ) -> None:
        access = KnowledgeAccess(
            user_id=kg_world.owner.id,
            legacy_id=kg_world.other_legacy.id,
            role="creator",
            can_review=True,
        )
        waiting = await ww.read_waiting(db_session, access)
        assert waiting.viewer.can_review is True
        assert waiting.details.count == 0
        assert waiting.details.sample == []
        assert waiting.details.newest_at is None

    async def test_admirer_cannot_review_and_runs_no_claim_query(
        self, db_session: AsyncSession, kg_world: World, test_user_3: User
    ) -> None:
        await _add_member(db_session, kg_world.legacy, test_user_3, "admirer")
        access = await _access(db_session, kg_world.legacy, test_user_3)
        statements: list[str] = []

        def _record(*args: Any) -> None:
            statements.append(str(args[2]))

        engine = db_session.bind.sync_engine  # type: ignore[union-attr]
        event.listen(engine, "before_cursor_execute", _record)
        try:
            waiting = await ww.read_waiting(db_session, access)
        finally:
            event.remove(engine, "before_cursor_execute", _record)

        assert waiting.viewer.role == "admirer"
        assert waiting.viewer.can_review is False
        assert waiting.details.count == 0
        assert waiting.details.sample == []
        assert waiting.details.newest_at is None
        assert statements == []


class TestParityWithSnapshot:
    async def test_baseline_matches(
        self, db_session: AsyncSession, kg_world: World
    ) -> None:
        for user in (kg_world.member, kg_world.owner):
            waiting, expected = await _assert_parity(db_session, kg_world.legacy, user)
            assert waiting.details.count == 5
            assert set(expected.values()) == {
                "Aunt Rose",
                "Chicago",
                "The Great Flood",
                "Springfield",
                "Rose's quilt",
            }

    async def test_another_members_personal_story(
        self, db_session: AsyncSession, kg_world: World
    ) -> None:
        await _gather(
            db_session, kg_world.personal_story, kg_world.legacy, "Secret Friend"
        )
        member, member_set = await _assert_parity(
            db_session, kg_world.legacy, kg_world.member
        )
        assert "Secret Friend" not in member_set.values()
        assert member.details.count == 5
        owner, owner_set = await _assert_parity(
            db_session, kg_world.legacy, kg_world.owner
        )
        assert "Secret Friend" in owner_set.values()
        assert owner.details.count == 6

    async def test_another_authors_draft(
        self, db_session: AsyncSession, kg_world: World
    ) -> None:
        draft = await make_story(
            db_session, kg_world.owner, kg_world.legacy, "A draft", "private"
        )
        draft.status = "draft"
        await db_session.commit()
        await _gather(db_session, draft, kg_world.legacy, "Draft Dan")

        member, member_set = await _assert_parity(
            db_session, kg_world.legacy, kg_world.member
        )
        assert "Draft Dan" not in member_set.values()
        assert member.details.count == 5
        owner, owner_set = await _assert_parity(
            db_session, kg_world.legacy, kg_world.owner
        )
        assert "Draft Dan" in owner_set.values()
        assert owner.details.count == 6

    async def test_mixed_evidence_is_counted_once(
        self, db_session: AsyncSession, kg_world: World
    ) -> None:
        # Aunt Rose is evidenced by two stories the member can read and by the
        # owner's personal story, which the member cannot.
        for user in (kg_world.member, kg_world.owner):
            waiting, expected = await _assert_parity(db_session, kg_world.legacy, user)
            assert list(expected.values()).count("Aunt Rose") == 1
            assert waiting.details.count == 5

    async def test_detail_known_only_from_an_unreadable_story_is_not_counted(
        self, db_session: AsyncSession, kg_world: World
    ) -> None:
        # Drop the readable evidence for Aunt Rose; only the personal story is left.
        for story in (kg_world.chicago_story, kg_world.springfield_story):
            await _gather(db_session, story, kg_world.legacy)
        member, member_set = await _assert_parity(
            db_session, kg_world.legacy, kg_world.member
        )
        assert "Aunt Rose" not in member_set.values()
        owner, owner_set = await _assert_parity(
            db_session, kg_world.legacy, kg_world.owner
        )
        assert "Aunt Rose" in owner_set.values()

    async def test_disputed_identity_is_not_counted(
        self, db_session: AsyncSession, kg_world: World
    ) -> None:
        identity = await find_claim(db_session, "is_a", "Aunt Rose")
        await k.dispute_claim(db_session, identity.id, kg_world.member.id)
        for user in (kg_world.member, kg_world.owner):
            waiting, expected = await _assert_parity(db_session, kg_world.legacy, user)
            assert "Aunt Rose" not in expected.values()
            assert waiting.details.count == 4

    async def test_confirmed_identity_is_not_counted(
        self, db_session: AsyncSession, kg_world: World
    ) -> None:
        identity = await find_claim(db_session, "is_a", "Chicago")
        await k.confirm_claim(db_session, identity.id, kg_world.member.id)
        for user in (kg_world.member, kg_world.owner):
            waiting, expected = await _assert_parity(db_session, kg_world.legacy, user)
            assert "Chicago" not in expected.values()
            assert waiting.details.count == 4

    async def test_the_legacys_subject_is_not_counted(
        self, db_session: AsyncSession, kg_world: World
    ) -> None:
        access = await _access(db_session, kg_world.legacy, kg_world.member)
        view = await ws.compute_world_view(db_session, access)
        # The subject is in the snapshot, as the object of a relationship fact.
        assert view.legacy.subject_node_id is not None
        assert kg_world.legacy.name in [n.name for n in view.nodes]

        waiting, _ = await _assert_parity(db_session, kg_world.legacy, kg_world.member)
        assert kg_world.legacy.name not in [d.name for d in waiting.details.sample]
        assert waiting.details.count == 5

    async def test_a_change_the_caller_cannot_see_leaves_the_read_identical(
        self, db_session: AsyncSession, kg_world: World
    ) -> None:
        before = await _read(db_session, kg_world.legacy, kg_world.member)

        await _gather(
            db_session,
            kg_world.personal_story,
            kg_world.legacy,
            "Secret Friend",
            "Secret Place",
            "Secret Cousin",
            "Secret Dog",
        )
        await _gathered_at(db_session, "Secret Friend", 60)

        after = await _read(db_session, kg_world.legacy, kg_world.member)
        assert after.model_dump() == before.model_dump()


class TestTelemetry:
    async def test_span_metric_and_log_carry_no_names(
        self,
        db_session: AsyncSession,
        kg_world: World,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        exporter = InMemorySpanExporter()
        provider = TracerProvider()
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        monkeypatch.setattr(ww, "tracer", provider.get_tracer("test"))
        before = WORLD_WAITING_DURATION._sum.get()  # type: ignore[attr-defined]

        with caplog.at_level(logging.INFO, logger="app.services.world_waiting"):
            waiting = await _read(db_session, kg_world.legacy, kg_world.member)

        assert WORLD_WAITING_DURATION._sum.get() > before  # type: ignore[attr-defined]
        (span,) = [
            s for s in exporter.get_finished_spans() if s.name == "world.waiting.read"
        ]
        attrs = dict(span.attributes or {})
        assert attrs["legacy_id"] == str(kg_world.legacy.id)
        assert attrs["can_review"] is True
        assert attrs["count"] == waiting.details.count == 5

        (record,) = [
            r for r in caplog.records if r.getMessage() == "world.waiting.served"
        ]
        assert record.legacy_id == str(kg_world.legacy.id)  # type: ignore[attr-defined]
        assert record.user_id == str(kg_world.member.id)  # type: ignore[attr-defined]
        assert record.can_review is True  # type: ignore[attr-defined]
        assert record.count == 5  # type: ignore[attr-defined]
        logged = str(record.__dict__)
        for detail in ("Aunt Rose", "Chicago", "Springfield", "quilt"):
            assert detail not in logged
