"""Question responses: latest wins, the 30-day lapse, isolation (question-engine 3.2)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.legacy import Legacy
from app.models.question_response import QuestionResponse
from app.models.user import User
from app.models.world import WorldChange
from app.services.questions.responses import (
    PUT_AWAY_DAYS,
    load_hidden_keys,
    upsert_response,
)

pytestmark = pytest.mark.asyncio

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


class TestUpsert:
    async def test_latest_response_wins(
        self, db_session: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        first = await upsert_response(
            db_session,
            user_id=test_user.id,
            legacy_id=test_legacy.id,
            question_key="k1",
            response="put_away",
            now=T0,
        )
        later = T0 + timedelta(days=2)
        second = await upsert_response(
            db_session,
            user_id=test_user.id,
            legacy_id=test_legacy.id,
            question_key="k1",
            response="answered",
            now=later,
        )
        await db_session.commit()

        assert first is second
        rows = (await db_session.execute(select(QuestionResponse))).scalars().all()
        assert len(rows) == 1
        assert rows[0].response == "answered"
        assert rows[0].updated_at.replace(tzinfo=timezone.utc) == later
        assert rows[0].created_at.replace(tzinfo=timezone.utc) == T0

    async def test_a_row_written_by_another_device_is_replaced_not_duplicated(
        self, db_session: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        """The other device's insert landed first; this reply must still win."""
        await db_session.execute(
            QuestionResponse.__table__.insert().values(
                user_id=test_user.id,
                legacy_id=test_legacy.id,
                question_key="k1",
                response="put_away",
                created_at=T0,
                updated_at=T0,
            )
        )
        later = T0 + timedelta(minutes=1)
        row = await upsert_response(
            db_session,
            user_id=test_user.id,
            legacy_id=test_legacy.id,
            question_key="k1",
            response="answered",
            now=later,
        )
        await db_session.commit()

        assert row.response == "answered"
        rows = (await db_session.execute(select(QuestionResponse))).scalars().all()
        assert len(rows) == 1
        assert rows[0].response == "answered"

    async def test_updates_story_and_conversation_references(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story: object,
    ) -> None:
        from app.models.story import Story

        assert isinstance(test_story, Story)
        await upsert_response(
            db_session,
            user_id=test_user.id,
            legacy_id=test_legacy.id,
            question_key="k1",
            response="answered",
            story_id=test_story.id,
            now=T0,
        )
        row = await upsert_response(
            db_session,
            user_id=test_user.id,
            legacy_id=test_legacy.id,
            question_key="k1",
            response="answered",
            now=T0 + timedelta(hours=1),
        )
        assert row.story_id is None

    async def test_writes_no_world_change(
        self, db_session: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        await upsert_response(
            db_session,
            user_id=test_user.id,
            legacy_id=test_legacy.id,
            question_key="k1",
            response="answered",
            now=T0,
        )
        await db_session.commit()
        count = await db_session.scalar(select(func.count()).select_from(WorldChange))
        assert count == 0


class TestHiddenKeys:
    async def test_answered_is_hidden_for_good(
        self, db_session: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        await upsert_response(
            db_session,
            user_id=test_user.id,
            legacy_id=test_legacy.id,
            question_key="a",
            response="answered",
            now=T0,
        )
        far = T0 + timedelta(days=PUT_AWAY_DAYS * 10)
        hidden = await load_hidden_keys(
            db_session, test_user.id, test_legacy.id, now=far
        )
        assert hidden == {"a"}

    async def test_put_away_lapses_after_thirty_days(
        self, db_session: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        await upsert_response(
            db_session,
            user_id=test_user.id,
            legacy_id=test_legacy.id,
            question_key="p",
            response="put_away",
            now=T0,
        )

        async def hidden_at(days: float) -> set[str]:
            return await load_hidden_keys(
                db_session,
                test_user.id,
                test_legacy.id,
                now=T0 + timedelta(days=days),
            )

        assert await hidden_at(0) == {"p"}
        assert await hidden_at(29.9) == {"p"}
        assert await hidden_at(30) == set()
        assert await hidden_at(45) == set()

    async def test_putting_away_again_restarts_the_clock(
        self, db_session: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        for when in (T0, T0 + timedelta(days=31)):
            await upsert_response(
                db_session,
                user_id=test_user.id,
                legacy_id=test_legacy.id,
                question_key="p",
                response="put_away",
                now=when,
            )
        hidden = await load_hidden_keys(
            db_session, test_user.id, test_legacy.id, now=T0 + timedelta(days=40)
        )
        assert hidden == {"p"}

    async def test_members_and_legacies_are_isolated(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
        test_legacy_2: Legacy,
    ) -> None:
        await upsert_response(
            db_session,
            user_id=test_user.id,
            legacy_id=test_legacy.id,
            question_key="mine",
            response="answered",
            now=T0,
        )
        await upsert_response(
            db_session,
            user_id=test_user_2.id,
            legacy_id=test_legacy.id,
            question_key="theirs",
            response="put_away",
            now=T0,
        )
        await upsert_response(
            db_session,
            user_id=test_user.id,
            legacy_id=test_legacy_2.id,
            question_key="elsewhere",
            response="answered",
            now=T0,
        )

        assert await load_hidden_keys(
            db_session, test_user.id, test_legacy.id, now=T0
        ) == {"mine"}
        assert await load_hidden_keys(
            db_session, test_user_2.id, test_legacy.id, now=T0
        ) == {"theirs"}
        assert await load_hidden_keys(
            db_session, test_user.id, test_legacy_2.id, now=T0
        ) == {"elsewhere"}
