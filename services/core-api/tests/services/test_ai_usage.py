"""Tests for the usage ledger helper (design D8)."""

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_usage import AIUsageEvent
from app.models.legacy import Legacy
from app.models.user import User
from app.services.ai_usage import UsageRecord, add_usage, record_usage


async def _events(db: AsyncSession) -> list[AIUsageEvent]:
    return list((await db.execute(select(AIUsageEvent))).scalars().all())


class TestRecordUsage:
    @pytest.mark.asyncio
    async def test_adds_row_to_callers_session_without_committing(
        self, db_session: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        job_id = uuid4()
        result = record_usage(
            db_session,
            user_id=test_user.id,
            legacy_id=test_legacy.id,
            operation="page.read",
            provider="bedrock",
            model="test-model",
            input_tokens=1500,
            output_tokens=300,
            images=1,
            job_id=job_id,
        )

        assert result is None
        # Pending in the caller's session; nothing flushed or committed yet.
        assert len([o for o in db_session.new if isinstance(o, AIUsageEvent)]) == 1

        await db_session.commit()
        row = (await _events(db_session))[0]
        assert row.user_id == test_user.id
        assert row.legacy_id == test_legacy.id
        assert row.operation == "page.read"
        assert (row.provider, row.model) == ("bedrock", "test-model")
        assert (row.input_tokens, row.output_tokens, row.images) == (1500, 300, 1)
        assert row.job_id == job_id
        assert row.key_source == "instance"
        assert row.audio_seconds is None

    @pytest.mark.asyncio
    async def test_row_disappears_when_caller_rolls_back(
        self, db_session: AsyncSession, test_user: User
    ) -> None:
        record_usage(
            db_session,
            user_id=test_user.id,
            legacy_id=None,
            operation="page.read",
            provider="bedrock",
            model="test-model",
        )
        await db_session.flush()
        assert len(await _events(db_session)) == 1

        await db_session.rollback()

        assert await _events(db_session) == []

    @pytest.mark.asyncio
    async def test_unreported_units_stay_empty(
        self, db_session: AsyncSession, test_user: User
    ) -> None:
        record_usage(
            db_session,
            user_id=test_user.id,
            legacy_id=None,
            operation="chat.message",
            provider="litellm",
            model="m",
        )
        await db_session.commit()

        row = (await _events(db_session))[0]
        assert row.input_tokens is None
        assert row.output_tokens is None
        assert row.audio_seconds is None
        assert row.images is None

    @pytest.mark.asyncio
    async def test_audio_seconds_accepts_float(
        self, db_session: AsyncSession, test_user: User
    ) -> None:
        record_usage(
            db_session,
            user_id=test_user.id,
            legacy_id=None,
            operation="transcription",
            provider="openai",
            model="m",
            audio_seconds=12.5,
        )
        await db_session.commit()

        assert (await _events(db_session))[0].audio_seconds == Decimal("12.5")


class TestAddUsage:
    @pytest.mark.asyncio
    async def test_usage_record_is_added_like_record_usage(
        self, db_session: AsyncSession, test_user: User
    ) -> None:
        event = add_usage(
            db_session,
            UsageRecord(
                user_id=test_user.id,
                legacy_id=None,
                operation="embedding",
                provider="bedrock",
                model="m",
                input_tokens=10,
            ),
        )
        assert event in db_session.new
        await db_session.commit()
        assert (await _events(db_session))[0].input_tokens == 10
