"""The capture draft step and status hooks (page-to-story design D7, task 8.2).

Every test runs under ``media_tripwire`` and ``story_tripwire``: the draft's
story creation and its source attachments must note their World changes.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
import logging
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_usage import AIUsageEvent
from app.models.capture import (
    STATUS_FAILED,
    STATUS_PENDING,
    STATUS_READY,
    STATUS_WAITING,
    STATUS_WORKING,
    Capture,
    CaptureMedia,
)
from app.models.derived_text import KIND_TRANSCRIPTION, DerivedText
from app.models.job import (
    STATUS_CANCELLED,
    STATUS_RUNNING,
    STATUS_WAITING as JOB_WAITING,
    Job,
)
from app.models.legacy import Legacy, LegacyMember
from app.models.media import Media
from app.models.person import Person
from app.models.question_response import QuestionResponse
from app.models.story import Story
from app.models.story_attachment import StoryAttachment
from app.models.user import User
from app.services.ai_usage import UsageRecord
from app.services.capture import draft as draft_module
from app.services.capture.draft import (
    CaptureNotAllowedError,
    CaptureStateError,
    CaptureWithdrawnError,
    draft_by_hand,
    make_draft,
)
from app.services.capture.hooks import capture_on_failed, capture_on_waiting
from app.services.capture.tidy import TidyResult, page_tidy
from app.services.knowledge_read import require_knowledge_access
from app.services.questions.read import read_questions
from app.services.questions.responses import upsert_response
from tests.test_media_access import _legacy, _member, _user

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("media_tripwire", "story_tripwire"),
]

PAGES = ["Dear Ruth,\nthe war is over.", "Your loving\nfather"]


@pytest.fixture(autouse=True)
def index_calls() -> Iterator[AsyncMock]:
    """Indexing after commit, without a background session or embeddings."""

    async def _no_db() -> AsyncIterator[object]:
        yield object()

    with (
        patch.object(draft_module, "get_db_for_background", _no_db),
        patch.object(
            draft_module, "index_story_chunks", new_callable=AsyncMock
        ) as index,
    ):
        yield index


async def _page(
    db: AsyncSession, owner: User, legacy: Legacy, text: str | None
) -> Media:
    """A confirmed private page upload (no gallery), with its transcription."""
    media = Media(
        owner_id=owner.id,
        filename="page.jpg",
        content_type="image/jpeg",
        size_bytes=1024,
        storage_path=f"user/{owner.id}/{uuid4()}.jpg",
        confirmed_at=datetime.now(UTC),
        upload_legacy_id=legacy.id,
    )
    db.add(media)
    await db.flush()
    if text is not None:
        db.add(
            DerivedText(
                media_id=media.id,
                kind=KIND_TRANSCRIPTION,
                language="en",
                provider="fake",
                model="fake-model",
                requested_by_user_id=owner.id,
                text=text,
            )
        )
        await db.flush()
    return media


async def _capture(
    db: AsyncSession,
    owner: User,
    legacy: Legacy,
    texts: list[str | None],
    *,
    status: str = STATUS_WORKING,
    job_status: str = STATUS_RUNNING,
    **fields: Any,
) -> tuple[Capture, list[Media], Job]:
    pages = [await _page(db, owner, legacy, text) for text in texts]
    job = Job(
        kind="page.read",
        status=job_status,
        priority=10,
        payload={},
        max_attempts=5,
        user_id=owner.id,
        legacy_id=legacy.id,
        locked_by="worker-1" if job_status == STATUS_RUNNING else None,
    )
    db.add(job)
    await db.flush()
    capture = Capture(
        legacy_id=legacy.id,
        user_id=owner.id,
        kind="page",
        status=status,
        job_id=job.id,
        **fields,
    )
    db.add(capture)
    await db.flush()
    job.payload = {"capture_id": str(capture.id)}
    # Reverse the given order in the table to prove ``position`` decides it.
    for position, media in reversed(list(enumerate(pages))):
        db.add(
            CaptureMedia(capture_id=capture.id, media_id=media.id, position=position)
        )
    await db.commit()
    return capture, pages, job


async def _scene(db: AsyncSession) -> tuple[User, Legacy]:
    author = await _user(db, "author")
    legacy = await _legacy(db, "Legacy", author)
    await db.commit()
    return author, legacy


async def _sources(db: AsyncSession, story: Story) -> list[StoryAttachment]:
    rows = await db.execute(
        select(StoryAttachment)
        .where(StoryAttachment.story_id == story.id)
        .order_by(StoryAttachment.position)
    )
    return list(rows.scalars().all())


async def _count(db: AsyncSession, model: type[Any]) -> int:
    return int((await db.execute(select(func.count()).select_from(model))).scalar_one())


async def _open_question(
    db: AsyncSession, author: User, legacy: Legacy
) -> tuple[str, str]:
    access = await require_knowledge_access(db, legacy_id=legacy.id, user_id=author.id)
    read = await read_questions(db, access, limit=1)
    await db.commit()
    question = read.body.questions[0]
    return question.id, question.text


class TestMakeDraft:
    async def test_reading_becomes_a_private_draft_with_sources_in_order(
        self, db_session: AsyncSession, index_calls: AsyncMock
    ) -> None:
        author, legacy = await _scene(db_session)
        capture, pages, _ = await _capture(db_session, author, legacy, PAGES)

        story = await make_draft(db_session, capture, tidy=page_tidy)

        assert story.author_id == author.id
        assert story.status == "draft"
        assert story.visibility == "private"
        assert story.content == "Dear Ruth, the war is over.\n\nYour loving father"
        assert story.teller_person_id is None
        sources = await _sources(db_session, story)
        assert [(a.media_id, a.role, a.position, a.range) for a in sources] == [
            (pages[0].id, "source", 0, None),
            (pages[1].id, "source", 1, None),
        ]
        await db_session.refresh(capture)
        assert capture.status == STATUS_READY
        assert capture.story_id == story.id
        assert capture.drafted_by_hand is False
        index_calls.assert_awaited_once()
        assert index_calls.await_args is not None
        assert index_calls.await_args.kwargs["story_id"] == story.id
        assert index_calls.await_args.kwargs["legacy_id"] == legacy.id

    async def test_page_without_text_adds_nothing(
        self, db_session: AsyncSession
    ) -> None:
        author, legacy = await _scene(db_session)
        capture, pages, _ = await _capture(
            db_session, author, legacy, ["First page", None]
        )

        story = await make_draft(db_session, capture, tidy=page_tidy)

        assert story.content == "First page"
        assert len(await _sources(db_session, story)) == 2

    async def test_page_text_looking_like_links_or_images_is_escaped_in_draft(
        self, db_session: AsyncSession
    ) -> None:
        author, legacy = await _scene(db_session)
        raw_page = (
            "Read [our letter](https://x.example), [note][ref],\n"
            "![portrait](https://x.example/p.png) and <https://x.example>.\n\n"
            "[ref]: https://x.example/ref"
        )
        capture, _, _ = await _capture(db_session, author, legacy, [raw_page])

        story = await make_draft(db_session, capture, tidy=page_tidy)

        assert story.content == (
            r"Read [our letter]\(https://x.example), [note][ref], "
            r"!\[portrait]\(https://x.example/p.png) and \<https://x.example>."
            "\n\n"
            r"[ref]\: https://x.example/ref"
        )

    async def test_a_second_call_returns_the_same_draft(
        self, db_session: AsyncSession, index_calls: AsyncMock
    ) -> None:
        author, legacy = await _scene(db_session)
        capture, _, _ = await _capture(db_session, author, legacy, PAGES)
        tidy = AsyncMock(side_effect=page_tidy)

        first = await make_draft(db_session, capture, tidy=tidy)
        second = await make_draft(db_session, capture, tidy=tidy)

        assert second.id == first.id
        assert await _count(db_session, Story) == 1
        assert tidy.await_count == 1
        assert index_calls.await_count == 1

    async def test_a_deleted_draft_is_not_made_again(
        self, db_session: AsyncSession
    ) -> None:
        author, legacy = await _scene(db_session)
        capture, _, _ = await _capture(
            db_session, author, legacy, PAGES, status=STATUS_READY
        )

        with pytest.raises(CaptureStateError):
            await make_draft(db_session, capture, tidy=page_tidy)
        assert await _count(db_session, Story) == 0

    async def test_question_quote_and_answered_response(
        self, db_session: AsyncSession
    ) -> None:
        author, legacy = await _scene(db_session)
        question_id, question_text = await _open_question(db_session, author, legacy)
        capture, _, _ = await _capture(
            db_session,
            author,
            legacy,
            PAGES,
            question_id=question_id,
            question_text=question_text,
        )

        story = await make_draft(
            db_session, capture, tidy=page_tidy, question_id=question_id
        )

        assert story.content == (
            f"> {question_text}\n\nDear Ruth, the war is over.\n\nYour loving father"
        )
        response = await db_session.get(
            QuestionResponse, (author.id, legacy.id, question_id)
        )
        assert response is not None
        assert response.response == "answered"
        assert response.story_id == story.id

    async def test_closed_question_keeps_the_quote_and_writes_no_response(
        self, db_session: AsyncSession
    ) -> None:
        author, legacy = await _scene(db_session)
        question_id, question_text = await _open_question(db_session, author, legacy)
        capture, _, _ = await _capture(
            db_session,
            author,
            legacy,
            PAGES,
            question_id=question_id,
            question_text=question_text,
        )
        # The member put the question away after making the capture.
        await upsert_response(
            db_session,
            user_id=author.id,
            legacy_id=legacy.id,
            question_key=question_id,
            response="put_away",
        )
        await db_session.commit()

        story = await make_draft(
            db_session, capture, tidy=page_tidy, question_id=question_id
        )

        assert story.content.startswith(f"> {question_text}\n\n")
        response = await db_session.get(
            QuestionResponse,
            (author.id, legacy.id, question_id),
            populate_existing=True,
        )
        assert response is not None
        assert response.response == "put_away"
        assert response.story_id is None
        assert await _count(db_session, QuestionResponse) == 1

    async def test_demoted_member_cannot_get_a_draft(
        self, db_session: AsyncSession
    ) -> None:
        author, legacy = await _scene(db_session)
        capture, _, _ = await _capture(db_session, author, legacy, PAGES)
        await db_session.execute(
            update(LegacyMember)
            .where(LegacyMember.user_id == author.id)
            .values(role="admirer")
        )
        await db_session.commit()

        with pytest.raises(CaptureNotAllowedError) as raised:
            await make_draft(db_session, capture, tidy=page_tidy)

        assert raised.value.reason == "not_allowed"
        await db_session.refresh(capture)
        assert capture.status == STATUS_WORKING
        assert capture.story_id is None
        assert await _count(db_session, Story) == 0
        assert await _count(db_session, StoryAttachment) == 0

    async def test_strategy_usage_is_written_with_the_draft(
        self, db_session: AsyncSession
    ) -> None:
        author, legacy = await _scene(db_session)
        capture, _, job = await _capture(db_session, author, legacy, PAGES)
        tidy = _usage_tidy(author, legacy, job)

        await make_draft(db_session, capture, tidy=tidy)

        rows = (await db_session.execute(select(AIUsageEvent))).scalars().all()
        assert [
            (r.operation, r.input_tokens, r.output_tokens, r.job_id) for r in rows
        ] == [("capture.tidy", 120, 80, job.id)]

    async def test_usage_and_draft_vanish_when_the_draft_rolls_back(
        self, db_session: AsyncSession, index_calls: AsyncMock
    ) -> None:
        author, legacy = await _scene(db_session)
        capture, _, job = await _capture(db_session, author, legacy, PAGES)
        tidy = _usage_tidy(author, legacy, job)

        async def lease_lost(db: AsyncSession) -> None:
            raise RuntimeError("lease lost")

        with pytest.raises(RuntimeError, match="lease lost"):
            await make_draft(db_session, capture, tidy=tidy, before_commit=lease_lost)

        assert await _count(db_session, AIUsageEvent) == 0
        assert await _count(db_session, Story) == 0
        assert await _count(db_session, StoryAttachment) == 0
        await db_session.refresh(capture)
        assert capture.status == STATUS_WORKING
        assert capture.story_id is None
        index_calls.assert_not_awaited()

    async def test_withdrawn_page_stops_the_draft(
        self, db_session: AsyncSession
    ) -> None:
        author, legacy = await _scene(db_session)
        capture, pages, _ = await _capture(db_session, author, legacy, PAGES)

        async def withdraw_then_tidy(texts: list[str]) -> TidyResult:
            # The member deletes page 2 while the text is tidied.
            await db_session.execute(
                CaptureMedia.__table__.delete().where(
                    CaptureMedia.media_id == pages[1].id
                )
            )
            await db_session.commit()
            return await page_tidy(texts)

        with pytest.raises(CaptureWithdrawnError):
            await make_draft(db_session, capture, tidy=withdraw_then_tidy)
        assert await _count(db_session, Story) == 0

    async def test_subject_teller_is_applied(self, db_session: AsyncSession) -> None:
        author, legacy = await _scene(db_session)
        capture, _, _ = await _capture(
            db_session,
            author,
            legacy,
            PAGES,
            teller_choice={
                "kind": "subject",
                "legacy_id": str(legacy.id),
                "confirmation": "deceased",
            },
        )

        story = await make_draft(db_session, capture, tidy=page_tidy)

        assert story.teller_person_id == legacy.person_id
        assert story.teller_confirmation == "deceased"

    @pytest.mark.parametrize(
        "choice",
        [
            # A subject without an account needs a confirmation.
            lambda legacy: {"kind": "subject", "legacy_id": str(legacy.id)},
            # A person the author cannot see.
            lambda legacy: {
                "kind": "person",
                "person_id": str(uuid4()),
                "confirmation": "knows",
            },
            # Not a valid choice at all.
            lambda legacy: {"kind": "nobody"},
        ],
    )
    async def test_refused_teller_leaves_the_draft_without_one(
        self, db_session: AsyncSession, choice: Any
    ) -> None:
        author, legacy = await _scene(db_session)
        capture, pages, _ = await _capture(
            db_session, author, legacy, PAGES, teller_choice=choice(legacy)
        )

        story = await make_draft(db_session, capture, tidy=page_tidy)

        assert story.teller_person_id is None
        assert story.teller_confirmation is None
        assert len(await _sources(db_session, story)) == len(pages)
        await db_session.refresh(capture)
        assert capture.status == STATUS_READY


async def _make(db: AsyncSession, capture: Capture, by_hand: bool) -> Story:
    """The draft by either path; both pass the capture's teller choice on."""
    if by_hand:
        return await draft_by_hand(db, capture)
    return await make_draft(db, capture, tidy=page_tidy)


def _refusals(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.getMessage() == "capture.teller_refused"]


@pytest.mark.parametrize("by_hand", [False, True], ids=["automated", "by_hand"])
class TestTellerPreset:
    """``resolve_teller`` decides; a refusal leaves a teller-less draft (D9)."""

    async def _scene_capture(
        self,
        db: AsyncSession,
        by_hand: bool,
        choice: Any,
    ) -> tuple[User, Legacy, Capture]:
        author, legacy = await _scene(db)
        fields: dict[str, Any] = {}
        if by_hand:
            fields = {"status": STATUS_WAITING, "job_status": JOB_WAITING}
        capture, _, _ = await _capture(
            db, author, legacy, PAGES, teller_choice=choice, **fields
        )
        return author, legacy, capture

    async def test_subject_without_an_account_with_confirmation(
        self, db_session: AsyncSession, by_hand: bool
    ) -> None:
        author, legacy = await _scene(db_session)
        capture, _, _ = await _capture(
            db_session,
            author,
            legacy,
            PAGES,
            teller_choice={
                "kind": "subject",
                "legacy_id": str(legacy.id),
                "confirmation": "knows",
            },
            **(
                {"status": STATUS_WAITING, "job_status": JOB_WAITING} if by_hand else {}
            ),
        )

        story = await _make(db_session, capture, by_hand)

        assert story.teller_person_id == legacy.person_id
        assert story.teller_confirmation == "knows"
        assert story.teller_confirmed_by == author.id
        assert story.teller_confirmed_at is not None
        assert story.author_id == author.id

    async def test_subject_without_an_account_and_no_confirmation_is_refused(
        self,
        db_session: AsyncSession,
        by_hand: bool,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        author, legacy, capture = await self._scene_capture(
            db_session,
            by_hand,
            {"kind": "subject", "legacy_id": str(uuid4())},
        )
        capture.teller_choice = {"kind": "subject", "legacy_id": str(legacy.id)}
        await db_session.commit()
        people_before = await _count(db_session, Person)

        with caplog.at_level(logging.INFO, logger=draft_module.logger.name):
            story = await _make(db_session, capture, by_hand)

        assert story.teller_person_id is None
        assert story.teller_confirmation is None
        assert story.author_id == author.id
        await db_session.refresh(capture)
        assert capture.status == STATUS_READY and capture.story_id == story.id
        refusals = _refusals(caplog)
        assert len(refusals) == 1
        assert refusals[0].__dict__["teller_kind"] == "subject"
        assert refusals[0].__dict__["status"] == 422
        assert await _count(db_session, Person) == people_before

    async def test_me_records_no_teller(
        self, db_session: AsyncSession, by_hand: bool, caplog: pytest.LogCaptureFixture
    ) -> None:
        _, _, capture = await self._scene_capture(db_session, by_hand, None)
        people_before = await _count(db_session, Person)

        with caplog.at_level(logging.INFO, logger=draft_module.logger.name):
            story = await _make(db_session, capture, by_hand)

        assert story.teller_person_id is None
        assert story.teller_confirmation is None
        assert _refusals(caplog) == []
        assert await _count(db_session, Person) == people_before

    async def test_an_existing_person_with_confirmation(
        self, db_session: AsyncSession, by_hand: bool
    ) -> None:
        author, legacy, capture = await self._scene_capture(db_session, by_hand, None)
        # A person the author created is one they can see in the legacy.
        uncle = Person(canonical_name="Uncle Bob", created_by_user_id=author.id)
        db_session.add(uncle)
        await db_session.flush()
        capture.teller_choice = {
            "kind": "person",
            "person_id": str(uncle.id),
            "confirmation": "deceased",
        }
        await db_session.commit()

        story = await _make(db_session, capture, by_hand)

        assert story.teller_person_id == uncle.id
        assert story.teller_confirmation == "deceased"

    async def test_a_new_person_with_confirmation(
        self, db_session: AsyncSession, by_hand: bool
    ) -> None:
        author, _, capture = await self._scene_capture(
            db_session,
            by_hand,
            {"kind": "new", "name": "  Aunt Vera ", "confirmation": "knows"},
        )
        people_before = await _count(db_session, Person)

        story = await _make(db_session, capture, by_hand)

        assert await _count(db_session, Person) == people_before + 1
        assert story.teller_person_id is not None
        person = await db_session.get(Person, story.teller_person_id)
        assert person is not None
        assert person.canonical_name == "Aunt Vera"
        assert person.user_id is None
        assert person.created_by_user_id == author.id
        assert story.teller_confirmation == "knows"

    async def test_a_member_is_named_through_their_person_record(
        self, db_session: AsyncSession, by_hand: bool
    ) -> None:
        author, legacy, capture = await self._scene_capture(db_session, by_hand, None)
        cousin = await _user(db_session, "cousin")
        await _member(db_session, legacy, cousin, "admirer")
        capture.teller_choice = {"kind": "member", "user_id": str(cousin.id)}
        await db_session.commit()

        story = await _make(db_session, capture, by_hand)

        assert story.teller_person_id is not None
        person = await db_session.get(Person, story.teller_person_id)
        assert person is not None and person.user_id == cousin.id
        # A member needs no confirmation.
        assert story.teller_confirmation is None
        assert story.author_id == author.id

    @pytest.mark.parametrize("case", ["other_legacy_person", "non_member", "subject"])
    async def test_choices_the_rules_refuse_leave_the_draft_without_a_teller(
        self,
        db_session: AsyncSession,
        by_hand: bool,
        caplog: pytest.LogCaptureFixture,
        case: str,
    ) -> None:
        author, _, capture = await self._scene_capture(db_session, by_hand, None)
        stranger = await _user(db_session, "stranger")
        elsewhere = await _legacy(db_session, "Elsewhere", stranger)
        hidden = Person(canonical_name="Hidden", created_by_user_id=stranger.id)
        db_session.add(hidden)
        await db_session.flush()
        choices: dict[str, Any] = {
            # A person from another legacy, made by someone else.
            "other_legacy_person": {
                "kind": "person",
                "person_id": str(hidden.id),
                "confirmation": "knows",
            },
            # A user who is not a member of the story's legacy.
            "non_member": {"kind": "member", "user_id": str(stranger.id)},
            # The subject of a legacy that is not the story's.
            "subject": {
                "kind": "subject",
                "legacy_id": str(elsewhere.id),
                "confirmation": "knows",
            },
        }
        capture.teller_choice = choices[case]
        await db_session.commit()
        people_before = await _count(db_session, Person)

        with caplog.at_level(logging.INFO, logger=draft_module.logger.name):
            story = await _make(db_session, capture, by_hand)

        assert story.teller_person_id is None
        assert story.teller_confirmation is None
        assert story.author_id == author.id
        assert len(_refusals(caplog)) == 1
        await db_session.refresh(capture)
        assert capture.status == STATUS_READY and capture.story_id == story.id
        assert await _count(db_session, Person) == people_before


def _usage_tidy(author: User, legacy: Legacy, job: Job) -> Any:
    async def tidy(texts: list[str]) -> TidyResult:
        return TidyResult(
            text="\n\n".join(texts),
            usage=[
                UsageRecord(
                    user_id=author.id,
                    legacy_id=legacy.id,
                    operation="capture.tidy",
                    provider="fake",
                    model="fake-haiku",
                    input_tokens=120,
                    output_tokens=80,
                    job_id=job.id,
                )
            ],
        )

    return tidy


class TestDraftByHand:
    @pytest.mark.parametrize(
        ("status", "job_status"),
        [(STATUS_WAITING, JOB_WAITING), (STATUS_FAILED, "failed")],
    )
    async def test_from_waiting_or_failed_makes_an_empty_draft(
        self, db_session: AsyncSession, status: str, job_status: str
    ) -> None:
        author, legacy = await _scene(db_session)
        capture, pages, job = await _capture(
            db_session, author, legacy, PAGES, status=status, job_status=job_status
        )

        story = await draft_by_hand(db_session, capture)

        assert story.content == ""
        assert story.status == "draft"
        assert [a.media_id for a in await _sources(db_session, story)] == [
            p.id for p in pages
        ]
        await db_session.refresh(capture)
        assert capture.status == STATUS_READY
        assert capture.story_id == story.id
        assert capture.drafted_by_hand is True
        await db_session.refresh(job)
        # A waiting job is cancelled; a failed one is left as it is.
        assert job.status == (
            STATUS_CANCELLED if job_status == JOB_WAITING else "failed"
        )

    async def test_keeps_only_the_question_quote(
        self, db_session: AsyncSession
    ) -> None:
        author, legacy = await _scene(db_session)
        question_id, question_text = await _open_question(db_session, author, legacy)
        capture, _, _ = await _capture(
            db_session,
            author,
            legacy,
            PAGES,
            status=STATUS_WAITING,
            job_status=JOB_WAITING,
            question_id=question_id,
            question_text=question_text,
        )

        story = await draft_by_hand(db_session, capture)

        assert story.content == f"> {question_text}\n\n"
        response = await db_session.get(
            QuestionResponse, (author.id, legacy.id, question_id)
        )
        assert response is not None and response.story_id == story.id

    @pytest.mark.parametrize("status", [STATUS_PENDING, STATUS_WORKING, STATUS_READY])
    async def test_other_states_are_refused(
        self, db_session: AsyncSession, status: str
    ) -> None:
        author, legacy = await _scene(db_session)
        capture, _, job = await _capture(
            db_session, author, legacy, PAGES, status=status
        )

        with pytest.raises(CaptureStateError):
            await draft_by_hand(db_session, capture)

        assert await _count(db_session, Story) == 0
        await db_session.refresh(job)
        assert job.status == STATUS_RUNNING
        await db_session.refresh(capture)
        assert capture.status == status
        assert capture.drafted_by_hand is False


class TestHooks:
    @pytest.mark.parametrize(
        ("hook", "expected"),
        [(capture_on_waiting, STATUS_WAITING), (capture_on_failed, STATUS_FAILED)],
    )
    async def test_hook_sets_the_capture_status(
        self, db_session: AsyncSession, hook: Any, expected: str
    ) -> None:
        author, legacy = await _scene(db_session)
        capture, _, job = await _capture(db_session, author, legacy, PAGES)

        await hook(db_session, job)
        await db_session.commit()

        await db_session.refresh(capture)
        assert capture.status == expected

    @pytest.mark.parametrize("hook", [capture_on_waiting, capture_on_failed])
    async def test_hook_leaves_a_ready_capture_alone(
        self, db_session: AsyncSession, hook: Any
    ) -> None:
        author, legacy = await _scene(db_session)
        capture, _, job = await _capture(db_session, author, legacy, PAGES)
        await make_draft(db_session, capture, tidy=page_tidy)

        await hook(db_session, job)
        await db_session.commit()

        await db_session.refresh(capture)
        assert capture.status == STATUS_READY
        assert capture.story_id is not None

    @pytest.mark.parametrize("hook", [capture_on_waiting, capture_on_failed])
    async def test_hook_of_a_superseded_job_does_nothing(
        self, db_session: AsyncSession, hook: Any
    ) -> None:
        author, legacy = await _scene(db_session)
        capture, _, job = await _capture(db_session, author, legacy, PAGES)
        capture.job_id = uuid4()  # a retry pointed the capture at a new job
        await db_session.commit()

        await hook(db_session, job)
        await db_session.commit()

        await db_session.refresh(capture)
        assert capture.status == STATUS_WORKING
