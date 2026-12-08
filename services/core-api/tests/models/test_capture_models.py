"""Tests for the capture, derived text and AI usage ledger models.

Constraints, defaults and cascade rules from the ``page-to-story`` design (D5,
D7, D8). The ``fk_db`` fixture (``conftest.py``) turns SQLite foreign keys on
so the cascade and SET NULL actions run.
"""

from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_usage import AIUsageEvent
from app.models.capture import (
    CAPTURE_STATUSES,
    KIND_PAGE,
    STATUS_PENDING,
    Capture,
    CaptureMedia,
)
from app.models.derived_text import (
    DERIVED_TEXT_KINDS,
    KIND_DESCRIPTION,
    KIND_TRANSCRIPTION,
    DerivedText,
)
from app.models.legacy import Legacy
from app.models.media import Media
from app.models.story import Story
from app.models.user import User

MIGRATIONS = Path(__file__).resolve().parents[2] / "alembic" / "versions"


async def _all(db: AsyncSession, model: type) -> list:
    return list((await db.execute(select(model))).scalars().all())


def _derived(media: Media, kind: str = KIND_TRANSCRIPTION, **kw) -> DerivedText:
    return DerivedText(
        media_id=media.id,
        kind=kind,
        provider="bedrock",
        model="test-model",
        text="Dear Anna, ...",
        **kw,
    )


def _capture(user: User, legacy: Legacy, **kw) -> Capture:
    return Capture(legacy_id=legacy.id, user_id=user.id, kind=KIND_PAGE, **kw)


def _usage(user: User, legacy: Legacy | None = None, **kw) -> AIUsageEvent:
    return AIUsageEvent(
        user_id=user.id,
        legacy_id=legacy.id if legacy else None,
        operation="page.read",
        provider="bedrock",
        model="test-model",
        **kw,
    )


class TestDerivedText:
    @pytest.mark.asyncio
    async def test_roundtrip_with_segments(
        self, fk_db: AsyncSession, test_media: Media, test_user: User
    ) -> None:
        segments = [{"start_ms": 0, "end_ms": 900, "speaker": None, "text": "Hi"}]
        fk_db.add(
            _derived(
                test_media,
                "transcript",
                language="en",
                requested_by_user_id=test_user.id,
                segments=segments,
                job_id=uuid4(),
            )
        )
        await fk_db.commit()

        row = (await _all(fk_db, DerivedText))[0]
        assert row.id is not None
        assert row.segments == segments
        assert row.language == "en"
        assert row.requested_by_user_id == test_user.id
        assert row.created_at is not None

    @pytest.mark.asyncio
    @pytest.mark.parametrize("kind", DERIVED_TEXT_KINDS)
    async def test_valid_kinds_accepted(
        self, fk_db: AsyncSession, test_media: Media, kind: str
    ) -> None:
        fk_db.add(_derived(test_media, kind))
        await fk_db.commit()
        assert len(await _all(fk_db, DerivedText)) == 1

    @pytest.mark.asyncio
    async def test_invalid_kind_rejected(
        self, fk_db: AsyncSession, test_media: Media
    ) -> None:
        fk_db.add(_derived(test_media, "summary"))
        with pytest.raises(IntegrityError):
            await fk_db.commit()

    @pytest.mark.asyncio
    async def test_one_row_per_media_and_kind(
        self, fk_db: AsyncSession, test_media: Media
    ) -> None:
        fk_db.add(_derived(test_media, KIND_TRANSCRIPTION))
        # A different kind for the same media is allowed.
        fk_db.add(_derived(test_media, KIND_DESCRIPTION))
        await fk_db.commit()

        fk_db.add(_derived(test_media, KIND_TRANSCRIPTION))
        with pytest.raises(IntegrityError):
            await fk_db.commit()

    @pytest.mark.asyncio
    async def test_deleting_media_deletes_derived_text(
        self, fk_db: AsyncSession, test_media: Media
    ) -> None:
        fk_db.add(_derived(test_media))
        await fk_db.commit()

        await fk_db.execute(delete(Media).where(Media.id == test_media.id))
        await fk_db.commit()

        assert await _all(fk_db, DerivedText) == []

    @pytest.mark.asyncio
    async def test_deleting_requester_keeps_text_and_clears_reference(
        self,
        fk_db: AsyncSession,
        test_media: Media,
        test_user_2: User,
    ) -> None:
        fk_db.add(_derived(test_media, requested_by_user_id=test_user_2.id))
        await fk_db.commit()

        await fk_db.execute(delete(User).where(User.id == test_user_2.id))
        await fk_db.commit()
        fk_db.expire_all()

        row = (await _all(fk_db, DerivedText))[0]
        assert row.requested_by_user_id is None
        assert row.text == "Dear Anna, ..."


class TestCapture:
    @pytest.mark.asyncio
    async def test_defaults(
        self, fk_db: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        fk_db.add(_capture(test_user, test_legacy))
        await fk_db.commit()

        row = (await _all(fk_db, Capture))[0]
        assert row.id is not None
        assert row.status == STATUS_PENDING
        assert row.drafted_by_hand is False
        assert row.story_id is None
        assert row.job_id is None
        assert row.teller_choice is None
        assert row.created_at is not None
        assert row.updated_at is not None

    @pytest.mark.asyncio
    async def test_question_and_teller_choice_roundtrip(
        self, fk_db: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        choice = {"kind": "member", "user_id": str(test_user.id)}
        fk_db.add(
            _capture(
                test_user,
                test_legacy,
                question_id="a" * 32,
                question_text="What did she cook?",
                teller_choice=choice,
            )
        )
        await fk_db.commit()

        row = (await _all(fk_db, Capture))[0]
        assert row.question_id == "a" * 32
        assert row.question_text == "What did she cook?"
        assert row.teller_choice == choice

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", CAPTURE_STATUSES)
    async def test_valid_statuses_accepted(
        self, fk_db: AsyncSession, test_user: User, test_legacy: Legacy, status: str
    ) -> None:
        fk_db.add(_capture(test_user, test_legacy, status=status))
        await fk_db.commit()
        assert len(await _all(fk_db, Capture)) == 1

    @pytest.mark.asyncio
    async def test_invalid_status_rejected(
        self, fk_db: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        fk_db.add(_capture(test_user, test_legacy, status="done"))
        with pytest.raises(IntegrityError):
            await fk_db.commit()

    @pytest.mark.asyncio
    async def test_kind_allows_page_only(
        self, fk_db: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        # ``recording`` is added by recording-to-story's migration, not here.
        fk_db.add(
            Capture(legacy_id=test_legacy.id, user_id=test_user.id, kind="recording")
        )
        with pytest.raises(IntegrityError):
            await fk_db.commit()

    @pytest.mark.asyncio
    async def test_deleting_story_keeps_capture_and_clears_story(
        self,
        fk_db: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        fk_db.add(_capture(test_user, test_legacy, story_id=test_story.id))
        await fk_db.commit()

        await fk_db.execute(delete(Story).where(Story.id == test_story.id))
        await fk_db.commit()
        fk_db.expire_all()

        row = (await _all(fk_db, Capture))[0]
        assert row.story_id is None

    @pytest.mark.asyncio
    async def test_deleting_legacy_deletes_capture(
        self, fk_db: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        fk_db.add(_capture(test_user, test_legacy))
        await fk_db.commit()

        await fk_db.execute(delete(Legacy).where(Legacy.id == test_legacy.id))
        await fk_db.commit()

        assert await _all(fk_db, Capture) == []

    @pytest.mark.asyncio
    async def test_deleting_user_deletes_capture(
        self, fk_db: AsyncSession, test_user_2: User, test_legacy: Legacy
    ) -> None:
        fk_db.add(_capture(test_user_2, test_legacy))
        await fk_db.commit()

        await fk_db.execute(delete(User).where(User.id == test_user_2.id))
        await fk_db.commit()

        assert await _all(fk_db, Capture) == []


class TestCaptureMedia:
    @pytest.mark.asyncio
    async def test_duplicate_pair_rejected(
        self,
        fk_db: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_media: Media,
    ) -> None:
        capture = _capture(test_user, test_legacy)
        fk_db.add(capture)
        await fk_db.flush()
        fk_db.add(
            CaptureMedia(capture_id=capture.id, media_id=test_media.id, position=0)
        )
        await fk_db.commit()

        fk_db.add(
            CaptureMedia(capture_id=capture.id, media_id=test_media.id, position=1)
        )
        with pytest.raises(IntegrityError):
            await fk_db.commit()

    @pytest.mark.asyncio
    async def test_deleting_capture_removes_rows_keeps_media(
        self,
        fk_db: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_media: Media,
    ) -> None:
        capture = _capture(test_user, test_legacy)
        fk_db.add(capture)
        await fk_db.flush()
        fk_db.add(
            CaptureMedia(capture_id=capture.id, media_id=test_media.id, position=0)
        )
        await fk_db.commit()
        media_id, capture_id = test_media.id, capture.id

        await fk_db.execute(delete(Capture).where(Capture.id == capture_id))
        await fk_db.commit()

        assert await _all(fk_db, CaptureMedia) == []
        assert (
            await fk_db.execute(select(Media).where(Media.id == media_id))
        ).scalar_one_or_none() is not None

    @pytest.mark.asyncio
    async def test_deleting_media_removes_capture_media_keeps_capture(
        self,
        fk_db: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_media: Media,
    ) -> None:
        capture = _capture(test_user, test_legacy)
        fk_db.add(capture)
        await fk_db.flush()
        fk_db.add(
            CaptureMedia(capture_id=capture.id, media_id=test_media.id, position=0)
        )
        await fk_db.commit()

        await fk_db.execute(delete(Media).where(Media.id == test_media.id))
        await fk_db.commit()

        assert await _all(fk_db, CaptureMedia) == []
        assert len(await _all(fk_db, Capture)) == 1


class TestAIUsageEvent:
    @pytest.mark.asyncio
    async def test_defaults_and_identity(
        self, fk_db: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        first, second = _usage(test_user, test_legacy), _usage(test_user)
        fk_db.add_all([first, second])
        await fk_db.commit()

        assert first.id is not None and second.id is not None
        assert first.id != second.id
        assert first.key_source == "instance"
        assert first.input_tokens is None
        assert first.output_tokens is None
        assert first.audio_seconds is None
        assert first.images is None
        assert first.created_at is not None

    @pytest.mark.asyncio
    async def test_units_roundtrip(self, fk_db: AsyncSession, test_user: User) -> None:
        fk_db.add(
            _usage(
                test_user,
                input_tokens=1200,
                output_tokens=340,
                audio_seconds=Decimal("12.5"),
                images=1,
                job_id=uuid4(),
            )
        )
        await fk_db.commit()

        row = (await _all(fk_db, AIUsageEvent))[0]
        assert (row.input_tokens, row.output_tokens, row.images) == (1200, 340, 1)
        assert row.audio_seconds == Decimal("12.5")
        assert row.job_id is not None

    @pytest.mark.asyncio
    async def test_key_source_member_rejected(
        self, fk_db: AsyncSession, test_user: User
    ) -> None:
        # ``member`` is reserved for member-ai-keys.
        fk_db.add(_usage(test_user, key_source="member"))
        with pytest.raises(IntegrityError):
            await fk_db.commit()

    @pytest.mark.asyncio
    async def test_deleting_user_deletes_usage(
        self, fk_db: AsyncSession, test_user_2: User
    ) -> None:
        fk_db.add(_usage(test_user_2))
        await fk_db.commit()

        await fk_db.execute(delete(User).where(User.id == test_user_2.id))
        await fk_db.commit()

        assert await _all(fk_db, AIUsageEvent) == []

    @pytest.mark.asyncio
    async def test_deleting_legacy_keeps_usage_without_legacy(
        self, fk_db: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        user_id = test_user.id
        fk_db.add(_usage(test_user, test_legacy))
        await fk_db.commit()

        await fk_db.execute(delete(Legacy).where(Legacy.id == test_legacy.id))
        await fk_db.commit()
        fk_db.expire_all()

        row = (await _all(fk_db, AIUsageEvent))[0]
        assert row.legacy_id is None
        assert row.user_id == user_id


class TestMigration:
    def test_single_revision_declares_the_tables_and_checks(self) -> None:
        files = list(MIGRATIONS.glob("*_add_captures_derived_texts_usage.py"))
        assert len(files) == 1
        source = files[0].read_text()
        for needle in (
            '"derived_texts"',
            '"captures"',
            '"capture_media"',
            '"ai_usage_events"',
            "ck_derived_texts_kind",
            "ck_captures_kind",
            "ck_captures_status",
            "ck_ai_usage_events_key_source",
            "uq_derived_texts_media_kind",
            "ix_ai_usage_events_user_id_created_at",
        ):
            assert needle in source
