"""Captures, derived text and AI usage follow the member's data (page-to-story 7.3).

Covers the data export and every deletion rule of the ``story-capture``,
``derived-text`` and ``ai-usage-ledger`` specs, through the real deletion
services, with SQLite foreign keys on (as PostgreSQL) and off (its default):
the services remove and null explicitly, and the database's ``ON DELETE``
actions are a second guarantee. Set ``TEST_DATABASE_URL`` to run them on
PostgreSQL.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_usage import AIUsageEvent
from app.models.capture import (
    KIND_PAGE,
    STATUS_READY,
    STATUS_WORKING,
    Capture,
    CaptureMedia,
)
from app.models.derived_text import KIND_TRANSCRIPTION, DerivedText
from app.models.job import Job
from app.models.legacy import Legacy
from app.models.media import Media
from app.models.story import Story
from app.models.user import User
from app.services import legacy as legacy_service
from app.services import media as media_service
from app.services import settings as settings_service
from app.services import story as story_service
from tests.test_knowledge_ownership import _delete_account, enforce_foreign_keys  # noqa: F401
from tests.test_media_access import _legacy, _media, _member

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture(params=["fk_on", "fk_off"])
async def fk_mode(db_session: AsyncSession, request: Any) -> AsyncGenerator[str, None]:
    if db_session.bind.dialect.name != "sqlite" or request.param == "fk_off":
        yield request.param
        return
    await db_session.commit()
    await db_session.execute(text("PRAGMA foreign_keys=ON"))
    yield request.param
    await db_session.rollback()
    await db_session.execute(text("PRAGMA foreign_keys=OFF"))


async def _capture(
    db: AsyncSession,
    user: User,
    legacy: Legacy,
    pages: list[Media],
    **fields: Any,
) -> Capture:
    capture = Capture(legacy_id=legacy.id, user_id=user.id, kind=KIND_PAGE, **fields)
    db.add(capture)
    await db.flush()
    # Added in reverse so the export's order comes from ``position``.
    for position, page in reversed(list(enumerate(pages))):
        db.add(CaptureMedia(capture_id=capture.id, media_id=page.id, position=position))
    await db.flush()
    return capture


def _derived(
    media: Media, requested_by: User | None, text_: str = "Dear Anna"
) -> DerivedText:
    return DerivedText(
        media_id=media.id,
        kind=KIND_TRANSCRIPTION,
        language="en",
        provider="bedrock",
        model="page-reader",
        requested_by_user_id=requested_by.id if requested_by else None,
        text=text_,
    )


def _job(user: User | None, legacy: Legacy | None) -> Job:
    return Job(
        kind="page.read",
        priority=0,
        payload={},
        max_attempts=3,
        user_id=user.id if user else None,
        legacy_id=legacy.id if legacy else None,
    )


def _usage(user: User, legacy: Legacy | None, **units: Any) -> AIUsageEvent:
    return AIUsageEvent(
        user_id=user.id,
        legacy_id=legacy.id if legacy else None,
        operation="page.read",
        provider="bedrock",
        model="page-reader",
        **units,
    )


async def _export(db: AsyncSession, user_id: UUID) -> dict[str, Any]:
    token, _ = settings_service._create_export_token(user_id)
    return await settings_service.get_user_data_export(db, user_id, token)


async def _all(db: AsyncSession, model: type) -> list[Any]:
    # Refresh rows the session already holds: the deletion services update in
    # bulk, and expiring everything would make later attribute reads lazy-load.
    rows = await db.execute(select(model).execution_options(populate_existing=True))
    return list(rows.scalars().all())


async def _count(db: AsyncSession, model: type) -> int:
    return (await db.execute(select(func.count()).select_from(model))).scalar_one()


async def _pages(db: AsyncSession, capture_id: UUID) -> list[UUID]:
    rows = await db.execute(
        select(CaptureMedia.media_id)
        .where(CaptureMedia.capture_id == capture_id)
        .order_by(CaptureMedia.position)
    )
    return list(rows.scalars().all())


class TestExport:
    async def test_export_lists_captures_with_pages_in_order(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        pages = [await _media(db_session, test_user) for _ in range(3)]
        read = await _capture(
            db_session,
            test_user,
            test_legacy,
            pages,
            status=STATUS_READY,
            story_id=test_story.id,
            question_id="q-first-home",
            question_text="Where was your first home?",
        )
        by_hand = await _capture(
            db_session, test_user, test_legacy, [pages[0]], drafted_by_hand=True
        )
        # Another member's capture is not in this export.
        theirs = await _media(db_session, test_user_2)
        await _capture(db_session, test_user_2, test_legacy, [theirs])
        await db_session.commit()

        data = await _export(db_session, test_user.id)

        by_id = {row["id"]: row for row in data["captures"]}
        assert set(by_id) == {str(read.id), str(by_hand.id)}
        exported = by_id[str(read.id)]
        assert {k: v for k, v in exported.items() if not k.endswith("_at")} == {
            "id": str(read.id),
            "legacy_id": str(test_legacy.id),
            "kind": "page",
            "status": "ready",
            "pages": [
                {"media_id": str(page.id), "position": position}
                for position, page in enumerate(pages)
            ],
            "story_id": str(test_story.id),
            "question_id": "q-first-home",
            "drafted_by_hand": False,
        }
        assert exported["created_at"] and exported["updated_at"]
        hand = by_id[str(by_hand.id)]
        assert hand["status"] == "pending"
        assert hand["story_id"] is None
        assert hand["question_id"] is None
        assert hand["drafted_by_hand"] is True
        assert hand["pages"] == [{"media_id": str(pages[0].id), "position": 0}]

    async def test_export_lists_derived_text_of_media_the_member_owns(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
    ) -> None:
        asked = await _media(db_session, test_user)
        asked_by_other = await _media(db_session, test_user)
        theirs = await _media(db_session, test_user_2)
        db_session.add_all(
            [
                _derived(asked, test_user, "My page"),
                _derived(asked_by_other, test_user_2, "Read for someone else"),
                # The member asked for it, but the page is not theirs.
                _derived(theirs, test_user, "Their page"),
            ]
        )
        await db_session.commit()

        data = await _export(db_session, test_user.id)

        by_media = {row["media_id"]: row for row in data["derived_texts"]}
        assert set(by_media) == {str(asked.id), str(asked_by_other.id)}
        mine = by_media[str(asked.id)]
        assert {k: v for k, v in mine.items() if k != "created_at"} == {
            "media_id": str(asked.id),
            "kind": "transcription",
            "language": "en",
            "provider": "bedrock",
            "model": "page-reader",
            "text": "My page",
            "segments": None,
            "requested_by_you": True,
        }
        assert mine["created_at"]
        other = by_media[str(asked_by_other.id)]
        assert other["text"] == "Read for someone else"
        assert other["requested_by_you"] is False
        # The export names no other account.
        assert str(test_user_2.id) not in str(data["derived_texts"])

    async def test_export_lists_the_members_usage(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
    ) -> None:
        db_session.add_all(
            [
                _usage(
                    test_user,
                    test_legacy,
                    input_tokens=1500,
                    output_tokens=300,
                    images=1,
                ),
                _usage(test_user, None, audio_seconds=Decimal("12.5")),
                _usage(test_user_2, test_legacy, input_tokens=9),
            ]
        )
        await db_session.commit()

        data = await _export(db_session, test_user.id)

        rows = sorted(data["ai_usage"], key=lambda row: row["legacy_id"] or "")
        assert [
            {k: v for k, v in row.items() if k != "created_at"} for row in rows
        ] == [
            {
                "legacy_id": None,
                "operation": "page.read",
                "provider": "bedrock",
                "model": "page-reader",
                "input_tokens": None,
                "output_tokens": None,
                "audio_seconds": 12.5,
                "images": None,
                "key_source": "instance",
            },
            {
                "legacy_id": str(test_legacy.id),
                "operation": "page.read",
                "provider": "bedrock",
                "model": "page-reader",
                "input_tokens": 1500,
                "output_tokens": 300,
                "audio_seconds": None,
                "images": 1,
                "key_source": "instance",
            },
        ]
        assert all(row["created_at"] for row in rows)

    async def test_export_without_captures_has_empty_sections(
        self, db_session: AsyncSession, test_user: User
    ) -> None:
        data = await _export(db_session, test_user.id)
        assert data["captures"] == []
        assert data["derived_texts"] == []
        assert data["ai_usage"] == []


class TestAccountDeletion:
    async def test_removes_captures_jobs_and_usage_and_clears_requester(
        self,
        fk_mode: str,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
    ) -> None:
        await _member(db_session, test_legacy, test_user_2, "advocate")
        leaver_page = await _media(db_session, test_user_2)
        keeper_page = await _media(db_session, test_user)
        await _capture(db_session, test_user_2, test_legacy, [leaver_page])
        kept = await _capture(db_session, test_user, test_legacy, [keeper_page])
        kept_text = _derived(keeper_page, test_user_2)
        db_session.add_all(
            [
                _job(test_user_2, test_legacy),
                _job(test_user, test_legacy),
                _job(None, None),
                _usage(test_user_2, test_legacy, input_tokens=5),
                _usage(test_user, test_legacy, input_tokens=7),
                kept_text,
            ]
        )
        await db_session.commit()
        leaver_id, keeper_id, kept_id = test_user_2.id, test_user.id, kept.id
        kept_text_id = kept_text.id

        await _delete_account(db_session, leaver_id)

        captures = await _all(db_session, Capture)
        assert [c.id for c in captures] == [kept_id]
        assert await _pages(db_session, kept_id) == [keeper_page.id]
        assert await _count(db_session, CaptureMedia) == 1
        assert sorted(
            (j.user_id for j in await _all(db_session, Job)), key=str
        ) == sorted([keeper_id, None], key=str)
        assert [u.user_id for u in await _all(db_session, AIUsageEvent)] == [keeper_id]
        # Another member's page keeps its text, without naming the leaver.
        (text_row,) = await _all(db_session, DerivedText)
        assert text_row.id == kept_text_id
        assert text_row.requested_by_user_id is None
        assert text_row.text == "Dear Anna"

    async def test_derived_text_of_the_leavers_pages_goes_with_them(
        self,
        enforce_foreign_keys: None,  # noqa: F811
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
    ) -> None:
        # Media leave with the account through the users cascade, so this rule
        # holds where the database enforces it (always, on PostgreSQL).
        own = await _media(db_session, test_user_2)
        db_session.add(_derived(own, test_user_2))
        await db_session.commit()

        await _delete_account(db_session, test_user_2.id)

        assert await _count(db_session, DerivedText) == 0
        assert await _count(db_session, Media) == 0

    async def test_deleting_the_creator_removes_others_captures_in_their_legacies(
        self,
        fk_mode: str,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
    ) -> None:
        # The creator's legacy goes with their account, and with it the other
        # member's captures and jobs there. Their usage stays, without it.
        elsewhere = await _legacy(db_session, "Elsewhere", test_user_2)
        await _member(db_session, test_legacy, test_user_2, "advocate")
        page = await _media(db_session, test_user_2)
        await _capture(db_session, test_user_2, test_legacy, [page])
        survivor = await _capture(db_session, test_user_2, elsewhere, [page])
        db_session.add_all(
            [
                _job(test_user_2, test_legacy),
                _job(test_user_2, elsewhere),
                _usage(test_user_2, test_legacy, input_tokens=5),
                _usage(test_user_2, elsewhere, input_tokens=6),
            ]
        )
        await db_session.commit()
        member_id, elsewhere_id, survivor_id = test_user_2.id, elsewhere.id, survivor.id

        await _delete_account(db_session, test_user.id)

        assert [c.id for c in await _all(db_session, Capture)] == [survivor_id]
        assert await _pages(db_session, survivor_id) == [page.id]
        assert await _count(db_session, CaptureMedia) == 1
        assert [j.legacy_id for j in await _all(db_session, Job)] == [elsewhere_id]
        usage = {u.input_tokens: u for u in await _all(db_session, AIUsageEvent)}
        assert set(usage) == {5, 6}
        assert usage[5].user_id == member_id and usage[5].legacy_id is None
        assert usage[6].legacy_id == elsewhere_id


class TestLegacyDeletion:
    async def test_removes_captures_and_jobs_and_keeps_usage_without_legacy(
        self,
        fk_mode: str,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
        test_legacy_2: Legacy,
    ) -> None:
        await _member(db_session, test_legacy, test_user_2, "advocate")
        creator_page = await _media(db_session, test_user)
        member_page = await _media(db_session, test_user_2)
        await _capture(db_session, test_user, test_legacy, [creator_page])
        await _capture(db_session, test_user_2, test_legacy, [member_page])
        other = await _capture(db_session, test_user, test_legacy_2, [creator_page])
        db_session.add_all(
            [
                _derived(member_page, test_user_2),
                _job(test_user, test_legacy),
                _job(test_user_2, test_legacy),
                _job(test_user, test_legacy_2),
                _usage(test_user, test_legacy, input_tokens=1),
                _usage(test_user_2, test_legacy, input_tokens=2),
                _usage(test_user, test_legacy_2, input_tokens=3),
            ]
        )
        await db_session.commit()
        other_id, legacy_2_id = other.id, test_legacy_2.id
        creator_id, member_id = test_user.id, test_user_2.id

        await legacy_service.delete_legacy(db_session, test_user.id, test_legacy.id)

        assert [c.id for c in await _all(db_session, Capture)] == [other_id]
        assert await _pages(db_session, other_id) == [creator_page.id]
        assert await _count(db_session, CaptureMedia) == 1
        assert [j.legacy_id for j in await _all(db_session, Job)] == [legacy_2_id]
        usage = {u.input_tokens: u for u in await _all(db_session, AIUsageEvent)}
        assert {n: (u.user_id, u.legacy_id) for n, u in usage.items()} == {
            1: (creator_id, None),
            2: (member_id, None),
            3: (creator_id, legacy_2_id),
        }
        # The pages and their text stay with their owners.
        assert await _count(db_session, Media) == 2
        assert await _count(db_session, DerivedText) == 1


class TestMediaDeletion:
    async def test_removes_its_derived_text_and_its_place_in_captures(
        self,
        fk_mode: str,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
    ) -> None:
        first = await _media(db_session, test_user)
        second = await _media(db_session, test_user)
        capture = await _capture(db_session, test_user, test_legacy, [first, second])
        db_session.add_all([_derived(first, test_user), _derived(second, test_user)])
        await db_session.commit()
        first_id, second_id, capture_id = first.id, second.id, capture.id

        await media_service.delete_media(db_session, test_user.id, first_id)

        assert [t.media_id for t in await _all(db_session, DerivedText)] == [second_id]
        assert [c.id for c in await _all(db_session, Capture)] == [capture_id]
        assert await _pages(db_session, capture_id) == [second_id]


class TestStoryDeletion:
    async def test_capture_remains_with_its_pages_and_no_draft(
        self,
        fk_mode: str,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        pages = [await _media(db_session, test_user) for _ in range(2)]
        capture = await _capture(
            db_session,
            test_user,
            test_legacy,
            pages,
            status=STATUS_READY,
            story_id=test_story.id,
        )
        db_session.add_all([_derived(page, test_user) for page in pages])
        await db_session.commit()
        capture_id = capture.id
        other = await _capture(
            db_session, test_user, test_legacy, pages[:1], status=STATUS_WORKING
        )
        await db_session.commit()

        await story_service.delete_story(db_session, test_user.id, test_story.id)

        rows = {c.id: c for c in await _all(db_session, Capture)}
        assert set(rows) == {capture_id, other.id}
        assert rows[capture_id].story_id is None
        assert rows[capture_id].status == STATUS_READY
        assert await _pages(db_session, capture_id) == [page.id for page in pages]
        # The pages and their text remain with their owner.
        texts = await _all(db_session, DerivedText)
        assert sorted(t.media_id for t in texts) == sorted(p.id for p in pages)
        assert all(t.requested_by_user_id == test_user.id for t in texts)
