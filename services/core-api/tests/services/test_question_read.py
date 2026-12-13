"""The questions read service (question-engine 4.1)."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.question_response import QuestionResponse
from app.models.user import User
from app.models.world import WorldChange
from app.providers.registry import ProviderRegistry
from app.services import world_snapshot as ws
from app.services.knowledge_read import KnowledgeAccess
from app.services.questions import read as read_module
from app.services.questions.read import read_questions
from app.services.questions.responses import upsert_response
from tests.kg_support import World

pytestmark = pytest.mark.asyncio

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)


def _access(world: World, user: User, role: str) -> KnowledgeAccess:
    return KnowledgeAccess(
        user_id=user.id,
        legacy_id=world.legacy.id,
        role=role,
        can_review=role in ("creator", "admin", "advocate"),
    )


async def _row_counts(db: AsyncSession) -> tuple[int, int]:
    responses = (
        await db.execute(select(func.count()).select_from(QuestionResponse))
    ).scalar_one()
    changes = (
        await db.execute(select(func.count()).select_from(WorldChange))
    ).scalar_one()
    return int(responses), int(changes)


class TestAdvocate:
    async def test_gets_gap_questions_then_starters(
        self, db_session: AsyncSession, kg_world: World
    ) -> None:
        access = _access(kg_world, kg_world.member, "advocate")

        result = await read_questions(db_session, access, limit=20, now=NOW)

        body = result.body
        assert body.viewer.can_review is True
        kinds = [q.kind for q in body.questions]
        assert kinds == sorted(kinds, key=lambda k: k != "gap")
        rules = [q.gap.rule for q in body.questions if q.gap]
        # The seeded world has an untold quilt and no residence.
        assert "no_home" in rules
        assert "object_untold" in rules
        quilt = next(
            q for q in body.questions if q.gap and q.gap.rule == "object_untold"
        )
        assert quilt.gap is not None and quilt.gap.node_id is not None
        assert "Rose's quilt" in quilt.text
        assert quilt.answer_with == ["story", "conversation", "recording"]

    async def test_limit_and_has_more_without_a_count(
        self, db_session: AsyncSession, kg_world: World
    ) -> None:
        access = _access(kg_world, kg_world.member, "advocate")

        first = await read_questions(db_session, access, limit=1, now=NOW)
        everything = await read_questions(
            db_session, access, lens="house", limit=20, now=NOW
        )

        assert len(first.body.questions) == 1
        assert first.body.has_more is True
        assert everything.body.has_more is False
        assert set(first.body.model_dump()) == {"viewer", "questions", "has_more"}

    async def test_lens_house_excludes_lensless_starters(
        self, db_session: AsyncSession, kg_world: World
    ) -> None:
        access = _access(kg_world, kg_world.member, "advocate")

        house = await read_questions(
            db_session, access, lens="house", limit=20, now=NOW
        )
        anyone = await read_questions(db_session, access, limit=20, now=NOW)

        assert {q.lens for q in house.body.questions} == {"house"}
        assert any(q.lens is None for q in anyone.body.questions)

    async def test_hidden_questions_are_left_out_and_the_digest_moves(
        self, db_session: AsyncSession, kg_world: World
    ) -> None:
        access = _access(kg_world, kg_world.member, "advocate")
        before = await read_questions(db_session, access, now=NOW)
        top = before.body.questions[0]

        await upsert_response(
            db_session,
            user_id=access.user_id,
            legacy_id=access.legacy_id,
            question_key=top.id,
            response="put_away",
            now=NOW,
        )
        await db_session.commit()
        after = await read_questions(db_session, access, now=NOW)

        assert top.id not in {q.id for q in after.body.questions}
        assert after.digest != before.digest
        # The put-away lapses after 30 days.
        lapsed = await read_questions(
            db_session, access, limit=20, now=NOW + timedelta(days=31)
        )
        assert top.id in {q.id for q in lapsed.body.questions}

    async def test_digest_is_stable_and_changes_with_the_date(
        self, db_session: AsyncSession, kg_world: World
    ) -> None:
        access = _access(kg_world, kg_world.member, "advocate")

        a = await read_questions(db_session, access, now=NOW)
        b = await read_questions(db_session, access, now=NOW + timedelta(hours=1))
        c = await read_questions(db_session, access, now=NOW + timedelta(days=1))

        assert a.digest == b.digest
        assert a.digest != c.digest


class TestBelowAdvocate:
    async def test_admirer_gets_nothing_and_no_rule_runs(
        self, db_session: AsyncSession, kg_world: World, test_user_3: User
    ) -> None:
        access = _access(kg_world, test_user_3, "admirer")

        with (
            patch.object(
                read_module, "gap_candidates", side_effect=AssertionError("ran rules")
            ),
            patch.object(
                read_module,
                "compute_world_view",
                side_effect=AssertionError("computed a view"),
            ),
        ):
            result = await read_questions(db_session, access, now=NOW)

        assert result.body.questions == []
        assert result.body.has_more is False
        assert result.body.viewer.can_review is False
        assert result.body.viewer.role == "admirer"


class TestReadsChangeNothing:
    async def test_no_row_no_change_no_model(
        self, db_session: AsyncSession, kg_world: World
    ) -> None:
        access = _access(kg_world, kg_world.member, "advocate")
        head = await ws.read_head(db_session, access.legacy_id)
        counts = await _row_counts(db_session)

        with (
            patch.object(
                ProviderRegistry,
                "get_llm_provider",
                side_effect=AssertionError("constructed an LLM provider"),
            ),
            patch.object(
                ProviderRegistry,
                "get_embedding_provider",
                side_effect=AssertionError("constructed an embedding provider"),
            ),
        ):
            await read_questions(db_session, access, now=NOW)

        assert not db_session.new
        assert not db_session.dirty
        assert not db_session.deleted
        assert await ws.read_head(db_session, access.legacy_id) == head
        assert await _row_counts(db_session) == counts


class TestTelemetry:
    async def test_log_event_names_rules_but_never_text_or_names(
        self,
        db_session: AsyncSession,
        kg_world: World,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        access = _access(kg_world, kg_world.member, "advocate")

        with caplog.at_level(logging.INFO, logger=read_module.logger.name):
            result = await read_questions(db_session, access, lens="house", now=NOW)

        records = [r for r in caplog.records if r.message == "world.questions.served"]
        assert len(records) == 1
        record = records[0]
        assert record.legacy_id == str(access.legacy_id)  # type: ignore[attr-defined]
        assert record.user_id == str(access.user_id)  # type: ignore[attr-defined]
        assert record.lens == "house"  # type: ignore[attr-defined]
        assert record.count == len(result.body.questions)  # type: ignore[attr-defined]
        assert record.rules == [  # type: ignore[attr-defined]
            q.gap.rule for q in result.body.questions if q.gap
        ]
        logged = str(record.__dict__)
        assert "Rose" not in logged
        for q in result.body.questions:
            assert q.text not in logged
