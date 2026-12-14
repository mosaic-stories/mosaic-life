"""World capture operations (``page-to-story`` design D7 and Contract, task 9.1).

``createCapture``, ``getCapture``, ``listCaptures``, ``draftCapture`` and
``retryCapture``. A refused create writes nothing: no capture, no page, no job,
no capture mark on the media and no rate-limit event.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_rate_limit import AIRateLimitEvent
from app.models.associations import MediaLegacy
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
    STATUS_FAILED as JOB_FAILED,
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_WAITING as JOB_WAITING,
    WAIT_NO_PROVIDER,
    Job,
)
from app.models.legacy import Legacy, LegacyMember
from app.models.media import Media
from app.models.person import Person
from app.models.story import Story
from app.models.story_attachment import StoryAttachment
from app.models.user import User
from app.models.world import WorldChange
from app.services.capture import create as create_module, draft as draft_module
from tests.conftest import create_auth_headers_for_user
from tests.kg_support import World
from tests.services.test_capture_draft import _capture
from tests.test_media_access import _attach, _story

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def no_indexing() -> Iterator[AsyncMock]:
    """Indexing after a draft commits, without a background session."""

    async def _no_db() -> AsyncIterator[object]:
        yield object()

    with (
        patch.object(draft_module, "get_db_for_background", _no_db),
        patch.object(
            draft_module, "index_story_chunks", new_callable=AsyncMock
        ) as index,
    ):
        yield index


def _base(legacy: Legacy | UUID) -> str:
    lid = legacy.id if isinstance(legacy, Legacy) else legacy
    return f"/api/world/v1/legacies/{lid}/captures"


def _h(user: User) -> dict[str, str]:
    return create_auth_headers_for_user(user)


async def _count(db: AsyncSession, model: type[Any]) -> int:
    return int((await db.execute(select(func.count()).select_from(model))).scalar_one())


async def _counts(db: AsyncSession) -> dict[str, int]:
    return {
        "captures": await _count(db, Capture),
        "pages": await _count(db, CaptureMedia),
        "jobs": await _count(db, Job),
        "limit_events": await _count(db, AIRateLimitEvent),
        "marked": int(
            (
                await db.execute(
                    select(func.count()).select_from(Media).where(Media.from_capture)
                )
            ).scalar_one()
        ),
    }


async def _upload(
    db: AsyncSession,
    owner: User,
    legacy: Legacy | None,
    *,
    confirmed: bool = True,
    content_type: str = "image/jpeg",
) -> Media:
    """A private page upload: confirmed, with its origin, in no gallery."""
    media = Media(
        owner_id=owner.id,
        filename="page.jpg",
        content_type=content_type,
        size_bytes=1024,
        storage_path=f"user/{owner.id}/{uuid4()}",
        confirmed_at=datetime.now(UTC) if confirmed else None,
        prepared_at=datetime.now(UTC) if confirmed else None,
        upload_legacy_id=legacy.id if legacy is not None else None,
    )
    db.add(media)
    await db.commit()
    return media


async def _create(
    client: AsyncClient,
    user: User,
    legacy: Legacy,
    media_ids: list[Any],
    **extra: Any,
) -> Response:
    return await client.post(
        _base(legacy),
        json={"kind": "page", "media_ids": [str(m) for m in media_ids], **extra},
        headers=_h(user),
    )


async def _admirer(db: AsyncSession, legacy: Legacy, user: User) -> None:
    db.add(LegacyMember(legacy_id=legacy.id, user_id=user.id, role="admirer"))
    await db.commit()


class TestCreateReadAndList:
    async def test_advocate_creates_polls_and_lists(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        member, legacy = kg_world.member, kg_world.legacy
        pages = [await _upload(db_session, member, legacy) for _ in range(3)]
        ids = [pages[2].id, pages[0].id, pages[1].id]
        changes_before = await _count(db_session, WorldChange)

        response = await _create(client, member, legacy, ids)

        assert response.status_code == 202, response.text
        assert response.headers["cache-control"] == "private, no-store"
        body = response.json()
        assert body["kind"] == "page"
        assert body["status"] == "pending"
        assert [p["media_id"] for p in body["pages"]] == [str(i) for i in ids]
        assert [p["position"] for p in body["pages"]] == [0, 1, 2]
        assert body["story_id"] is None
        assert body["question_id"] is None
        assert body["waiting_reason"] is None
        assert body["can_write_myself"] is False
        assert body["can_retry"] is False
        assert set(body) == {
            "transcript",
            "id",
            "kind",
            "status",
            "pages",
            "story_id",
            "question_id",
            "waiting_reason",
            "can_write_myself",
            "can_retry",
            "created_at",
            "updated_at",
        }

        capture = await db_session.get(Capture, UUID(body["id"]))
        assert capture is not None
        job = (await db_session.execute(select(Job))).scalar_one()
        assert (job.kind, job.status, job.attempts) == ("page.read", "queued", 0)
        assert job.payload == {"capture_id": body["id"]}
        assert job.user_id == member.id and job.legacy_id == legacy.id
        assert job.dedupe_key == f"capture:{capture.id}:create"
        assert capture.job_id == job.id

        marked = (
            (await db_session.execute(select(Media).where(Media.from_capture)))
            .scalars()
            .all()
        )
        assert {m.id for m in marked} == {p.id for p in pages}
        # The pages are in no gallery and the capture is in no member's view.
        assert await _count(db_session, MediaLegacy) == 0
        assert await _count(db_session, WorldChange) == changes_before

        polled = await client.get(f"{_base(legacy)}/{body['id']}", headers=_h(member))
        assert polled.status_code == 200
        assert polled.json() == body

        listed = await client.get(f"{_base(legacy)}?open=true", headers=_h(member))
        assert listed.status_code == 200
        assert [c["id"] for c in listed.json()["captures"]] == [body["id"]]

        await db_session.execute(
            update(Capture)
            .where(Capture.id == capture.id)
            .values(status=STATUS_READY)
            .execution_options(synchronize_session=False)
        )
        await db_session.commit()
        still = await client.get(f"{_base(legacy)}", headers=_h(member))
        assert [c["id"] for c in still.json()["captures"]] == [body["id"]]
        open_only = await client.get(f"{_base(legacy)}?open=true", headers=_h(member))
        assert open_only.json()["captures"] == []

    async def test_list_is_newest_first_and_at_most_twenty(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        member, legacy = kg_world.member, kg_world.legacy
        # Explicit times: the test database's now() has one-second resolution.
        made = [
            Capture(
                legacy_id=legacy.id,
                user_id=member.id,
                kind="page",
                created_at=datetime(2026, 12, 1, 12, 0, index, tzinfo=UTC),
            )
            for index in range(23)
        ]
        db_session.add_all(made)
        await db_session.commit()

        listed = (await client.get(_base(legacy), headers=_h(member))).json()

        ids = [c["id"] for c in listed["captures"]]
        assert ids == [str(c.id) for c in reversed(made)][:20]

    async def test_story_filter_returns_the_capture_that_made_the_story(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        member, legacy = kg_world.member, kg_world.legacy
        story = await _story(db_session, author=member, legacy=legacy)
        made = Capture(
            legacy_id=legacy.id,
            user_id=member.id,
            kind="recording",
            status=STATUS_READY,
            story_id=story.id,
        )
        other = Capture(legacy_id=legacy.id, user_id=member.id, kind="page")
        db_session.add_all([made, other])
        await db_session.commit()
        changes_before = await _count(db_session, WorldChange)

        listed = await client.get(
            f"{_base(legacy)}?story_id={story.id}", headers=_h(member)
        )

        assert listed.status_code == 200
        assert [c["id"] for c in listed.json()["captures"]] == [str(made.id)]
        assert await _count(db_session, WorldChange) == changes_before

    async def test_story_filter_finds_a_capture_beyond_the_newest_twenty(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        member, legacy = kg_world.member, kg_world.legacy
        story = await _story(db_session, author=member, legacy=legacy)
        # The oldest capture made the story; 21 newer ones push it out of the list.
        oldest = Capture(
            legacy_id=legacy.id,
            user_id=member.id,
            kind="recording",
            status=STATUS_READY,
            story_id=story.id,
            created_at=datetime(2026, 11, 1, 12, 0, 0, tzinfo=UTC),
        )
        newer = [
            Capture(
                legacy_id=legacy.id,
                user_id=member.id,
                kind="page",
                created_at=datetime(2026, 12, 1, 12, 0, index, tzinfo=UTC),
            )
            for index in range(21)
        ]
        db_session.add_all([oldest, *newer])
        await db_session.commit()

        plain = (await client.get(_base(legacy), headers=_h(member))).json()
        assert str(oldest.id) not in [c["id"] for c in plain["captures"]]

        listed = await client.get(
            f"{_base(legacy)}?story_id={story.id}", headers=_h(member)
        )

        assert [c["id"] for c in listed.json()["captures"]] == [str(oldest.id)]

    async def test_story_filter_never_returns_another_members_capture(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        legacy = kg_world.legacy
        story = await _story(db_session, author=kg_world.member, legacy=legacy)
        db_session.add(
            Capture(
                legacy_id=legacy.id,
                user_id=kg_world.member.id,
                kind="recording",
                status=STATUS_READY,
                story_id=story.id,
            )
        )
        await db_session.commit()

        theirs = await client.get(
            f"{_base(legacy)}?story_id={story.id}", headers=_h(kg_world.owner)
        )

        assert theirs.status_code == 200
        assert theirs.json()["captures"] == []

    async def test_story_filter_with_open_is_empty_for_a_ready_capture(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        member, legacy = kg_world.member, kg_world.legacy
        story = await _story(db_session, author=member, legacy=legacy)
        db_session.add(
            Capture(
                legacy_id=legacy.id,
                user_id=member.id,
                kind="recording",
                status=STATUS_READY,
                story_id=story.id,
            )
        )
        await db_session.commit()

        listed = await client.get(
            f"{_base(legacy)}?story_id={story.id}&open=true", headers=_h(member)
        )

        assert listed.status_code == 200
        assert listed.json()["captures"] == []

    async def test_story_filter_for_an_unknown_story_is_empty(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        member, legacy = kg_world.member, kg_world.legacy
        db_session.add(Capture(legacy_id=legacy.id, user_id=member.id, kind="page"))
        await db_session.commit()

        listed = await client.get(
            f"{_base(legacy)}?story_id={uuid4()}", headers=_h(member)
        )

        assert listed.status_code == 200
        assert listed.json()["captures"] == []

    async def test_waiting_shows_its_reason_and_the_choices(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        member, legacy = kg_world.member, kg_world.legacy
        capture, _, job = await _capture(
            db_session,
            member,
            legacy,
            ["one"],
            status=STATUS_WAITING,
            job_status=JOB_WAITING,
        )
        job.wait_reason = WAIT_NO_PROVIDER
        await db_session.commit()

        body = (
            await client.get(f"{_base(legacy)}/{capture.id}", headers=_h(member))
        ).json()

        assert body["status"] == "waiting"
        assert body["waiting_reason"] == "no_provider"
        assert body["can_write_myself"] is True
        assert body["can_retry"] is False

    async def test_failed_offers_both_choices_without_error_text(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        member, legacy = kg_world.member, kg_world.legacy
        capture, _, job = await _capture(
            db_session,
            member,
            legacy,
            ["one"],
            status=STATUS_FAILED,
            job_status=JOB_FAILED,
        )
        job.last_error = "provider_error: secret details"
        await db_session.commit()

        response = await client.get(f"{_base(legacy)}/{capture.id}", headers=_h(member))

        body = response.json()
        assert body["can_write_myself"] is True and body["can_retry"] is True
        assert body["waiting_reason"] is None
        assert "secret" not in response.text

    async def test_requires_a_session(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        response = await client.post(
            _base(kg_world.legacy),
            json={"kind": "page", "media_ids": [str(uuid4())]},
        )
        assert response.status_code == 401


class TestAccess:
    async def test_admirer_is_403_and_nothing_is_written(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        test_user_3: User,
    ) -> None:
        await _admirer(db_session, kg_world.legacy, test_user_3)
        page = await _upload(db_session, test_user_3, kg_world.legacy)

        response = await _create(client, test_user_3, kg_world.legacy, [page.id])

        assert response.status_code == 403
        assert set((await _counts(db_session)).values()) == {0}

    async def test_non_member_is_403(
        self, client: AsyncClient, kg_world: World, test_user_3: User
    ) -> None:
        response = await _create(client, test_user_3, kg_world.legacy, [uuid4()])
        assert response.status_code == 403

    async def test_admirer_cannot_draft_or_retry(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        test_user_3: User,
    ) -> None:
        await _admirer(db_session, kg_world.legacy, test_user_3)
        for action in ("draft", "retry"):
            response = await client.post(
                f"{_base(kg_world.legacy)}/{uuid4()}/{action}",
                headers=_h(test_user_3),
            )
            assert response.status_code == 403

    async def test_another_members_capture_is_404_like_a_missing_one(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        legacy = kg_world.legacy
        capture, _, _ = await _capture(
            db_session,
            kg_world.member,
            legacy,
            ["one"],
            status=STATUS_FAILED,
            job_status=JOB_FAILED,
        )
        jobs_before = await _count(db_session, Job)

        for method, suffix in (
            ("get", ""),
            ("post", "/draft"),
            ("post", "/retry"),
        ):
            theirs = await client.request(
                method.upper(),
                f"{_base(legacy)}/{capture.id}{suffix}",
                headers=_h(kg_world.owner),
            )
            missing = await client.request(
                method.upper(),
                f"{_base(legacy)}/{uuid4()}{suffix}",
                headers=_h(kg_world.owner),
            )
            assert theirs.status_code == missing.status_code == 404, suffix
            assert theirs.json() == missing.json(), suffix

        listed = await client.get(_base(legacy), headers=_h(kg_world.owner))
        assert listed.json()["captures"] == []
        assert await _count(db_session, Job) == jobs_before
        await db_session.refresh(capture)
        assert capture.status == STATUS_FAILED and capture.story_id is None


class TestRefusedCreates:
    async def _expect_nothing(
        self, db: AsyncSession, response: Response, status: int = 422
    ) -> None:
        assert response.status_code == status, response.text
        assert set((await _counts(db)).values()) == {0}

    async def test_private_upload_with_origin_and_no_gallery_row_is_accepted(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        member, legacy = kg_world.member, kg_world.legacy
        page = await _upload(db_session, member, legacy)
        # Their own unpublished draft is not sharing.
        draft = await _story(db_session, author=member, legacy=legacy, status="draft")
        await _attach(db_session, draft, page, added_by=member)
        await db_session.commit()

        response = await _create(client, member, legacy, [page.id])

        assert response.status_code == 202, response.text
        assert await _count(db_session, MediaLegacy) == 0

    async def test_a_page_with_another_legacys_origin_is_refused(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        member = kg_world.member
        page = await _upload(db_session, member, kg_world.other_legacy)

        response = await _create(client, member, kg_world.legacy, [page.id])

        await self._expect_nothing(db_session, response)

    async def test_a_page_with_no_origin_is_refused(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        page = await _upload(db_session, kg_world.member, None)

        response = await _create(client, kg_world.member, kg_world.legacy, [page.id])

        await self._expect_nothing(db_session, response)

    async def test_eleven_pages_are_refused(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        pages = [
            await _upload(db_session, kg_world.member, kg_world.legacy)
            for _ in range(11)
        ]

        response = await _create(
            client, kg_world.member, kg_world.legacy, [p.id for p in pages]
        )

        await self._expect_nothing(db_session, response)

    async def test_ten_pages_are_accepted(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        pages = [
            await _upload(db_session, kg_world.member, kg_world.legacy)
            for _ in range(10)
        ]

        response = await _create(
            client, kg_world.member, kg_world.legacy, [p.id for p in pages]
        )

        assert response.status_code == 202
        assert len(response.json()["pages"]) == 10

    async def test_no_pages_are_refused(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        response = await _create(client, kg_world.member, kg_world.legacy, [])
        await self._expect_nothing(db_session, response)

    async def test_a_repeated_page_is_refused(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        page = await _upload(db_session, kg_world.member, kg_world.legacy)

        response = await _create(
            client, kg_world.member, kg_world.legacy, [page.id, page.id]
        )

        await self._expect_nothing(db_session, response)

    async def test_someone_elses_media_is_refused_like_missing_media(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        theirs = await _upload(db_session, kg_world.owner, kg_world.legacy)

        other = await _create(client, kg_world.member, kg_world.legacy, [theirs.id])
        missing = await _create(client, kg_world.member, kg_world.legacy, [uuid4()])

        await self._expect_nothing(db_session, other)
        assert missing.status_code == 422
        assert other.json() == missing.json()

    async def test_an_unconfirmed_upload_is_refused(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        page = await _upload(
            db_session, kg_world.member, kg_world.legacy, confirmed=False
        )

        response = await _create(client, kg_world.member, kg_world.legacy, [page.id])

        await self._expect_nothing(db_session, response)

    async def test_a_non_image_is_refused(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        good = await _upload(db_session, kg_world.member, kg_world.legacy)
        pdf = await _upload(
            db_session,
            kg_world.member,
            kg_world.legacy,
            content_type="application/pdf",
        )

        response = await _create(
            client, kg_world.member, kg_world.legacy, [good.id, pdf.id]
        )

        await self._expect_nothing(db_session, response)

    async def test_a_page_in_a_gallery_is_refused(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        page = await _upload(db_session, kg_world.member, kg_world.legacy)
        db_session.add(
            MediaLegacy(
                media_id=page.id,
                legacy_id=kg_world.legacy.id,
                role="primary",
                position=0,
            )
        )
        await db_session.commit()

        response = await _create(client, kg_world.member, kg_world.legacy, [page.id])

        await self._expect_nothing(db_session, response)

    async def test_a_page_in_a_published_story_is_refused(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        member, legacy = kg_world.member, kg_world.legacy
        page = await _upload(db_session, member, legacy)
        story = await _story(db_session, author=member, legacy=legacy)
        await _attach(db_session, story, page, added_by=member)
        await db_session.commit()
        assert isinstance(story, Story)

        response = await _create(client, member, legacy, [page.id])

        await self._expect_nothing(db_session, response)
        assert await _count(db_session, StoryAttachment) == 1

    async def test_an_unknown_question_is_refused(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        page = await _upload(db_session, kg_world.member, kg_world.legacy)

        response = await _create(
            client,
            kg_world.member,
            kg_world.legacy,
            [page.id],
            question_id="no-such-question",
        )

        await self._expect_nothing(db_session, response)

    async def test_a_malformed_teller_is_refused(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        page = await _upload(db_session, kg_world.member, kg_world.legacy)

        response = await _create(
            client,
            kg_world.member,
            kg_world.legacy,
            [page.id],
            teller={"kind": "nobody"},
        )

        await self._expect_nothing(db_session, response)


class TestQuestionAndTeller:
    async def test_an_open_question_is_stored_with_its_text(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        member, legacy = kg_world.member, kg_world.legacy
        questions = (
            await client.get(
                f"/api/world/v1/legacies/{legacy.id}/questions?limit=20",
                headers=_h(member),
            )
        ).json()["questions"]
        question = questions[0]
        page = await _upload(db_session, member, legacy)

        response = await _create(
            client, member, legacy, [page.id], question_id=question["id"]
        )

        assert response.status_code == 202, response.text
        assert response.json()["question_id"] == question["id"]
        capture = await db_session.get(Capture, UUID(response.json()["id"]))
        assert capture is not None
        assert capture.question_text == question["text"]

    async def test_the_teller_choice_is_stored_after_its_shape_is_checked(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        member, legacy = kg_world.member, kg_world.legacy
        page = await _upload(db_session, member, legacy)
        choice = {"kind": "member", "user_id": str(kg_world.owner.id)}

        response = await _create(client, member, legacy, [page.id], teller=choice)

        assert response.status_code == 202, response.text
        capture = await db_session.get(Capture, UUID(response.json()["id"]))
        assert capture is not None
        assert capture.teller_choice == choice

    async def test_no_teller_stores_none(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        member, legacy = kg_world.member, kg_world.legacy
        page = await _upload(db_session, member, legacy)

        response = await _create(client, member, legacy, [page.id], teller=None)

        capture = await db_session.get(Capture, UUID(response.json()["id"]))
        assert capture is not None and capture.teller_choice is None


class TestTellerChoice:
    """The teller choice is checked at create and applied when the draft is made."""

    async def _stored(
        self, client: AsyncClient, db: AsyncSession, kg_world: World, teller: Any
    ) -> tuple[Response, Capture | None]:
        page = await _upload(db, kg_world.member, kg_world.legacy)
        response = await _create(
            client, kg_world.member, kg_world.legacy, [page.id], teller=teller
        )
        capture = None
        if response.status_code == 202:
            capture = await db.get(Capture, UUID(response.json()["id"]))
        return response, capture

    async def test_every_valid_shape_is_stored(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        legacy_id = str(kg_world.legacy.id)
        person = Person(
            canonical_name="Uncle Bob", created_by_user_id=kg_world.member.id
        )
        db_session.add(person)
        await db_session.commit()
        valid: list[tuple[Any, Any]] = [
            (None, None),
            (
                {"kind": "subject", "legacy_id": legacy_id, "confirmation": "knows"},
                {"kind": "subject", "legacy_id": legacy_id, "confirmation": "knows"},
            ),
            (
                {"kind": "subject", "legacy_id": legacy_id},
                {"kind": "subject", "legacy_id": legacy_id, "confirmation": None},
            ),
            (
                {"kind": "member", "user_id": str(kg_world.owner.id)},
                {"kind": "member", "user_id": str(kg_world.owner.id)},
            ),
            (
                {"kind": "person", "person_id": str(person.id)},
                {"kind": "person", "person_id": str(person.id), "confirmation": None},
            ),
            (
                {"kind": "new", "name": " Aunt Vera ", "confirmation": "deceased"},
                {"kind": "new", "name": "Aunt Vera", "confirmation": "deceased"},
            ),
        ]
        for sent, expected in valid:
            response, capture = await self._stored(client, db_session, kg_world, sent)
            assert response.status_code == 202, (sent, response.text)
            assert capture is not None and capture.teller_choice == expected

    @pytest.mark.parametrize(
        "teller",
        [
            {"kind": "nobody"},
            {"kind": "new", "name": "Aunt Vera"},  # a new person needs a confirmation
            {"kind": "new", "name": "   ", "confirmation": "knows"},
            {"kind": "new", "name": "Vera", "confirmation": "maybe"},
            {"kind": "subject"},  # no legacy
            {"kind": "member", "user_id": "not-a-uuid"},
            {"kind": "person", "person_id": str(uuid4()), "extra": 1},
            "me",
        ],
    )
    async def test_an_invalid_shape_is_422_and_writes_nothing(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        teller: Any,
    ) -> None:
        people_before = await _count(db_session, Person)
        page = await _upload(db_session, kg_world.member, kg_world.legacy)

        response = await _create(
            client, kg_world.member, kg_world.legacy, [page.id], teller=teller
        )

        assert response.status_code == 422, response.text
        assert set((await _counts(db_session)).values()) == {0}
        assert await _count(db_session, Person) == people_before

    async def test_the_choice_is_not_in_any_capture_response(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        member, legacy = kg_world.member, kg_world.legacy
        teller = {
            "kind": "subject",
            "legacy_id": str(legacy.id),
            "confirmation": "knows",
        }
        response, capture = await self._stored(client, db_session, kg_world, teller)
        assert capture is not None

        polled = await client.get(f"{_base(legacy)}/{capture.id}", headers=_h(member))
        listed = await client.get(_base(legacy), headers=_h(member))

        for body in (response.json(), polled.json(), listed.json()["captures"][0]):
            assert "teller" not in body and "teller_choice" not in body
            assert "knows" not in str(body)

    async def _draft_with(
        self,
        client: AsyncClient,
        db: AsyncSession,
        kg_world: World,
        teller: Any,
    ) -> Story:
        """Create with ``teller``, then write it by hand (the same ``make_draft``)."""
        response, capture = await self._stored(client, db, kg_world, teller)
        assert response.status_code == 202, response.text
        assert capture is not None
        capture.status = STATUS_WAITING
        await db.commit()
        drafted = await client.post(
            f"{_base(kg_world.legacy)}/{capture.id}/draft", headers=_h(kg_world.member)
        )
        assert drafted.status_code == 200, drafted.text
        story = await db.get(
            Story, UUID(drafted.json()["story_id"]), populate_existing=True
        )
        assert story is not None
        return story

    async def test_a_subject_without_an_account_with_confirmation_tells_the_draft(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        legacy = kg_world.legacy
        teller = {
            "kind": "subject",
            "legacy_id": str(legacy.id),
            "confirmation": "knows",
        }

        story = await self._draft_with(client, db_session, kg_world, teller)

        assert story.teller_person_id == legacy.person_id
        assert story.teller_confirmation == "knows"
        assert story.author_id == kg_world.member.id

    async def test_a_subject_without_confirmation_leaves_the_author_as_teller(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        teller = {"kind": "subject", "legacy_id": str(kg_world.legacy.id)}

        with caplog.at_level("INFO", logger=draft_module.logger.name):
            story = await self._draft_with(client, db_session, kg_world, teller)

        assert story.teller_person_id is None and story.teller_confirmation is None
        assert [r for r in caplog.records if r.getMessage() == "capture.teller_refused"]

    async def test_me_records_no_teller(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        story = await self._draft_with(client, db_session, kg_world, None)

        assert story.teller_person_id is None

    async def test_an_existing_person_tells_the_draft(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        person = Person(
            canonical_name="Uncle Bob", created_by_user_id=kg_world.member.id
        )
        db_session.add(person)
        await db_session.commit()
        teller = {
            "kind": "person",
            "person_id": str(person.id),
            "confirmation": "knows",
        }

        story = await self._draft_with(client, db_session, kg_world, teller)

        assert story.teller_person_id == person.id

    async def test_a_new_person_with_confirmation_tells_the_draft(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        people_before = await _count(db_session, Person)
        teller = {"kind": "new", "name": "Aunt Vera", "confirmation": "deceased"}

        story = await self._draft_with(client, db_session, kg_world, teller)

        assert await _count(db_session, Person) == people_before + 1
        person = await db_session.get(Person, story.teller_person_id)
        assert person is not None and person.canonical_name == "Aunt Vera"
        assert story.teller_confirmation == "deceased"

    async def test_a_refused_choice_still_makes_the_draft_without_a_teller(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        stranger = Person(
            canonical_name="Stranger", created_by_user_id=kg_world.owner.id
        )
        db_session.add(stranger)
        await db_session.commit()
        # Made by another member, in no way visible to this one.
        teller = {
            "kind": "person",
            "person_id": str(stranger.id),
            "confirmation": "knows",
        }

        story = await self._draft_with(client, db_session, kg_world, teller)

        assert story.status == "draft" and story.teller_person_id is None


class TestRateLimit:
    async def _fill(self, db: AsyncSession, user: User, count: int = 20) -> None:
        db.add_all(
            AIRateLimitEvent(user_id=user.id, bucket="capture") for _ in range(count)
        )
        await db.commit()

    async def test_over_the_limit_is_429_with_retry_after_and_writes_nothing(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        member, legacy = kg_world.member, kg_world.legacy
        page = await _upload(db_session, member, legacy)
        await self._fill(db_session, member)

        response = await _create(client, member, legacy, [page.id])

        assert response.status_code == 429
        assert response.headers["Retry-After"] == "3600"
        counts = await _counts(db_session)
        assert counts["captures"] == counts["pages"] == counts["jobs"] == 0
        assert counts["marked"] == 0
        assert counts["limit_events"] == 20

    async def test_the_limit_is_per_member(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        await self._fill(db_session, kg_world.owner)
        page = await _upload(db_session, kg_world.member, kg_world.legacy)

        response = await _create(client, kg_world.member, kg_world.legacy, [page.id])

        assert response.status_code == 202

    async def test_retry_counts_against_the_bucket(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        member, legacy = kg_world.member, kg_world.legacy
        capture, _, _ = await _capture(
            db_session,
            member,
            legacy,
            ["one"],
            status=STATUS_FAILED,
            job_status=JOB_FAILED,
        )
        await self._fill(db_session, member)
        jobs_before = await _count(db_session, Job)

        response = await client.post(
            f"{_base(legacy)}/{capture.id}/retry", headers=_h(member)
        )

        assert response.status_code == 429
        assert response.headers["Retry-After"] == "3600"
        assert await _count(db_session, Job) == jobs_before
        await db_session.refresh(capture)
        assert capture.status == STATUS_FAILED

    async def test_a_retry_refused_after_the_read_counts_nothing(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        member, legacy = kg_world.member, kg_world.legacy
        capture, _, _ = await _capture(
            db_session,
            member,
            legacy,
            ["one"],
            status=STATUS_FAILED,
            job_status=JOB_FAILED,
        )
        real = create_module.get_own_capture

        async def read_then_lose_the_race(*args: Any, **kwargs: Any) -> Capture:
            found = await real(*args, **kwargs)
            # Another retry wins between this read and the locked re-check.
            await db_session.execute(
                update(Capture)
                .where(Capture.id == capture.id)
                .values(status=STATUS_PENDING)
            )
            await db_session.commit()
            return found

        monkeypatch.setattr(create_module, "get_own_capture", read_then_lose_the_race)
        events_before = (await _counts(db_session))["limit_events"]

        response = await client.post(
            f"{_base(legacy)}/{capture.id}/retry", headers=_h(member)
        )

        assert response.status_code == 409
        assert (await _counts(db_session))["limit_events"] == events_before


class TestAtomicCreate:
    async def test_a_failure_after_the_job_is_queued_rolls_back_both(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        member, legacy = kg_world.member, kg_world.legacy
        page = await _upload(db_session, member, legacy)
        real_enqueue = create_module.enqueue

        async def enqueue_then_fail(*args: Any, **kwargs: Any) -> Job:
            await real_enqueue(*args, **kwargs)
            raise RuntimeError("boom")

        with (
            patch.object(create_module, "enqueue", enqueue_then_fail),
            pytest.raises(RuntimeError),
        ):
            await _create(client, member, legacy, [page.id])

        counts = await _counts(db_session)
        assert counts["captures"] == counts["pages"] == counts["jobs"] == 0
        assert counts["marked"] == 0


class TestDraftCapture:
    @pytest.mark.parametrize(
        ("status", "job_status"),
        [(STATUS_WAITING, JOB_WAITING), (STATUS_FAILED, JOB_FAILED)],
    )
    async def test_drafts_from_waiting_and_failed(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        status: str,
        job_status: str,
    ) -> None:
        member, legacy = kg_world.member, kg_world.legacy
        capture, pages, job = await _capture(
            db_session,
            member,
            legacy,
            ["Dear Ruth", None],
            status=status,
            job_status=job_status,
        )

        response = await client.post(
            f"{_base(legacy)}/{capture.id}/draft", headers=_h(member)
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "ready"
        assert body["can_write_myself"] is False and body["can_retry"] is False
        story = await db_session.get(Story, UUID(body["story_id"]))
        assert story is not None
        assert (story.status, story.visibility) == ("draft", "private")
        assert story.author_id == member.id
        assert story.content == ""
        sources = (
            (
                await db_session.execute(
                    select(StoryAttachment)
                    .where(StoryAttachment.story_id == story.id)
                    .order_by(StoryAttachment.position)
                )
            )
            .scalars()
            .all()
        )
        assert [s.media_id for s in sources] == [p.id for p in pages]
        assert {s.role for s in sources} == {"source"}
        await db_session.refresh(capture)
        assert capture.drafted_by_hand is True
        await db_session.refresh(job)
        expected = STATUS_CANCELLED if status == STATUS_WAITING else JOB_FAILED
        assert job.status == expected

    @pytest.mark.parametrize(
        ("status", "job_status"),
        [
            (STATUS_PENDING, STATUS_QUEUED),
            (STATUS_WORKING, STATUS_RUNNING),
        ],
    )
    async def test_from_pending_or_working_is_409_and_changes_nothing(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        status: str,
        job_status: str,
    ) -> None:
        member, legacy = kg_world.member, kg_world.legacy
        capture, _, job = await _capture(
            db_session,
            member,
            legacy,
            ["Dear Ruth"],
            status=status,
            job_status=job_status,
        )
        stories_before = await _count(db_session, Story)

        response = await client.post(
            f"{_base(legacy)}/{capture.id}/draft", headers=_h(member)
        )

        assert response.status_code == 409
        assert await _count(db_session, Story) == stories_before
        await db_session.refresh(capture)
        await db_session.refresh(job)
        assert capture.status == status and capture.story_id is None
        assert job.status == job_status

    async def test_from_ready_is_409(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        member, legacy = kg_world.member, kg_world.legacy
        capture, _, _ = await _capture(
            db_session,
            member,
            legacy,
            ["Dear Ruth"],
            status=STATUS_WAITING,
            job_status=JOB_WAITING,
        )
        stories_before = await _count(db_session, Story)
        first = await client.post(
            f"{_base(legacy)}/{capture.id}/draft", headers=_h(member)
        )
        assert first.status_code == 200

        again = await client.post(
            f"{_base(legacy)}/{capture.id}/draft", headers=_h(member)
        )

        assert again.status_code == 409
        assert await _count(db_session, Story) == stories_before + 1


class TestRetryCapture:
    async def test_retries_a_failed_capture_with_a_new_job(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        member, legacy = kg_world.member, kg_world.legacy
        capture, pages, old_job = await _capture(
            db_session,
            member,
            legacy,
            ["page one text", None, None],
            status=STATUS_FAILED,
            job_status=JOB_FAILED,
        )
        old_job.attempts = old_job.max_attempts
        await db_session.commit()
        old_id = old_job.id

        response = await client.post(
            f"{_base(legacy)}/{capture.id}/retry", headers=_h(member)
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "pending"
        assert body["can_retry"] is False and body["can_write_myself"] is False
        assert [p["media_id"] for p in body["pages"]] == [str(p.id) for p in pages]

        jobs = (
            (await db_session.execute(select(Job).order_by(Job.created_at, Job.id)))
            .scalars()
            .all()
        )
        assert len(jobs) == 2
        new = next(j for j in jobs if j.id != old_id)
        assert new.kind == "page.read"
        assert (new.status, new.attempts, new.reschedules) == ("queued", 0, 0)
        assert new.payload == {"capture_id": str(capture.id)}
        assert new.dedupe_key == f"capture:{capture.id}:retry:1"
        await db_session.refresh(capture)
        await db_session.refresh(old_job)
        assert capture.job_id == new.id and capture.status == STATUS_PENDING
        assert old_job.status == JOB_FAILED
        # What was read is kept, so only the other pages are read again.
        kept = (
            (
                await db_session.execute(
                    select(DerivedText.media_id).where(
                        DerivedText.kind == KIND_TRANSCRIPTION
                    )
                )
            )
            .scalars()
            .all()
        )
        assert list(kept) == [pages[0].id]

    async def test_a_second_retry_counts_on(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        member, legacy = kg_world.member, kg_world.legacy
        capture, _, _ = await _capture(
            db_session,
            member,
            legacy,
            ["one"],
            status=STATUS_FAILED,
            job_status=JOB_FAILED,
        )
        url = f"{_base(legacy)}/{capture.id}/retry"
        assert (await client.post(url, headers=_h(member))).status_code == 200
        await db_session.execute(
            update(Capture)
            .where(Capture.id == capture.id)
            .values(status=STATUS_FAILED)
            .execution_options(synchronize_session=False)
        )
        await db_session.commit()

        assert (await client.post(url, headers=_h(member))).status_code == 200

        keys = set(
            (await db_session.execute(select(Job.dedupe_key))).scalars().all()
        ) - {None}
        assert keys == {
            f"capture:{capture.id}:retry:1",
            f"capture:{capture.id}:retry:2",
        }

    @pytest.mark.parametrize(
        ("status", "job_status"),
        [
            (STATUS_PENDING, STATUS_QUEUED),
            (STATUS_WORKING, STATUS_RUNNING),
            (STATUS_WAITING, JOB_WAITING),
        ],
    )
    async def test_from_any_other_state_is_409_and_counts_nothing(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        status: str,
        job_status: str,
    ) -> None:
        member, legacy = kg_world.member, kg_world.legacy
        capture, _, job = await _capture(
            db_session,
            member,
            legacy,
            ["one"],
            status=status,
            job_status=job_status,
        )

        response = await client.post(
            f"{_base(legacy)}/{capture.id}/retry", headers=_h(member)
        )

        assert response.status_code == 409
        assert await _count(db_session, Job) == 1
        assert await _count(db_session, AIRateLimitEvent) == 0
        await db_session.refresh(capture)
        assert capture.status == status and capture.job_id == job.id


@pytest.mark.parametrize(
    "mode", ["none", "made", "failed", "edited", "poll", "deceased", "member"]
)
async def test_recording_capture(
    client: AsyncClient, db_session: AsyncSession, kg_world: World, mode: str
) -> None:
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from app.adapters.transcription import (
        Segment,
        Transcript,
        TranscriptionFailure,
        PollAgain,
    )
    from app.models.ai_usage import AIUsageEvent
    from app.services.capture import recording
    from tests.services.test_capture_page_read import _claim_and_run

    sessions = async_sessionmaker(
        db_session.bind, expire_on_commit=False, autoflush=False
    )
    member, legacy = kg_world.member, kg_world.legacy
    h = _h(member)
    path = _base(legacy)
    questions = f"/api/world/v1/legacies/{legacy.id}/questions?limit=20"
    q = (await client.get(questions, headers=h)).json()["questions"][0]
    assert "recording" in q["answer_with"]
    audio = await _upload(db_session, member, legacy, content_type="audio/mpeg")
    audio.duration_ms = 1800000
    basis = "deceased" if mode == "deceased" else "knows"
    audio.consent = {
        "basis": basis,
        "confirmed_by": str(member.id),
        "confirmed_at": "2026-12-01T12:00:00+00:00",
        "version": 1,
    }
    await db_session.commit()
    teller = (
        {"kind": "member", "user_id": str(kg_world.owner.id)}
        if mode == "member"
        else {"kind": "new", "name": "Rose"}
    )
    data = {
        "kind": "recording",
        "media_id": str(audio.id),
        "question_id": q["id"],
        "teller": teller,
    }
    assert (
        await client.post(path, headers=_h(kg_world.owner), json=data)
    ).status_code == 422
    response = await client.post(path, headers=h, json=data)
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["transcript"]["status"] == "pending"
    cid = UUID(body["id"])
    capture = await db_session.get(Capture, cid)
    assert capture and capture.job_id
    transcript = Transcript(
        "whisper",
        "tiny",
        "en",
        [Segment(start_ms=0, end_ms=1000, text="My words.")],
        1800,
    )
    provider = AsyncMock()
    provider.transcribe.return_value = (
        transcript if mode == "made" else PollAgain("batch") if mode == "poll" else None
    )
    if mode in ("failed", "edited"):
        provider.transcribe.side_effect = TranscriptionFailure()
    with (
        patch.object(recording, "get_provider", return_value=provider),
        patch.object(recording, "get_provider_registry", side_effect=ValueError),
    ):
        await _claim_and_run(sessions, capture.job_id)
        db_session.expire(capture)
        await db_session.refresh(capture)
        if mode == "poll":
            job = await db_session.get(Job, capture.job_id)
            assert job and job.attempts == 0 and job.reschedules == 1
            return
        assert capture.status == "ready"
        assert capture.story_id
        story = await db_session.get(Story, capture.story_id)
        assert (
            story
            and story.status == "draft"
            and story.content.startswith("> " + q["text"])
        )
        if mode != "member":
            assert (
                story.teller_confirmation == basis
                and story.teller_confirmed_by == member.id
            )
            assert story.teller_confirmed_at and story.teller_confirmed_at.day == 1
        assert q["id"] not in [
            question["id"]
            for question in (await client.get(questions, headers=h)).json()["questions"]
        ]
        if mode in ("failed", "edited"):
            assert capture.transcript_status == "failed"
            if mode == "edited":
                story.content = "I wrote this."
                await db_session.commit()
            retry = await client.post(f"{path}/{cid}/retry", headers=h)
            assert retry.status_code in (200, 202), retry.text
            await db_session.refresh(capture)
            provider.transcribe.side_effect = None
            provider.transcribe.return_value = transcript
            assert capture.job_id
            await _claim_and_run(sessions, capture.job_id)
            await db_session.refresh(story)
            await db_session.refresh(capture)
            assert story.id == capture.story_id
            assert (
                story.content == "I wrote this."
                if mode == "edited"
                else story.content.endswith("My words.")
            )
        if mode in ("failed", "edited", "made"):
            assert capture.transcript_status == "made"
            usage = (
                await db_session.execute(
                    select(AIUsageEvent).where(AIUsageEvent.operation == "transcribe")
                )
            ).scalar_one()
            assert (
                usage.audio_seconds == 1800
                and usage.user_id == member.id
                and usage.legacy_id == legacy.id
            )
        else:
            assert capture.transcript_status == "unavailable"


async def test_recording_rejects_non_audio_and_missing_consent(
    client: AsyncClient, db_session: AsyncSession, kg_world: World
) -> None:
    member, legacy = kg_world.member, kg_world.legacy
    media = await _upload(db_session, member, legacy)
    data = {"kind": "recording", "media_id": str(media.id)}
    assert (
        await client.post(_base(legacy), headers=_h(member), json=data)
    ).status_code == 422
    media.content_type = "audio/mpeg"
    media.duration_ms = 800
    await db_session.commit()
    assert (
        await client.post(_base(legacy), headers=_h(member), json=data)
    ).status_code == 422


# ---------------------------------------------------------------------------
# Recording captures with photos (photo-intake D9)
# ---------------------------------------------------------------------------


async def _recording(db: AsyncSession, member: User, legacy: Legacy) -> Media:
    audio = await _upload(db, member, legacy, content_type="audio/mpeg")
    audio.duration_ms = 60000
    audio.consent = {
        "basis": "knows",
        "confirmed_by": str(member.id),
        "confirmed_at": "2026-12-01T12:00:00+00:00",
        "version": 1,
    }
    await db.commit()
    return audio


async def _gallery_photo(db: AsyncSession, owner: User, legacy: Legacy) -> Media:
    photo = await _upload(db, owner, None)
    db.add(MediaLegacy(media_id=photo.id, legacy_id=legacy.id, role="primary"))
    await db.commit()
    return photo


class TestRecordingIllustrations:
    async def _post(
        self, client: AsyncClient, world: World, audio: Media, photos: list[Any]
    ) -> Response:
        return await client.post(
            _base(world.legacy),
            headers=_h(world.member),
            json={
                "kind": "recording",
                "media_id": str(audio.id),
                "illustrations": [str(p) for p in photos],
            },
        )

    async def test_gallery_photo_becomes_an_illustration_after_the_source(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        from app.services.capture.tidy import empty_tidy

        member, owner, legacy = kg_world.member, kg_world.owner, kg_world.legacy
        audio = await _recording(db_session, member, legacy)
        gallery = await _gallery_photo(db_session, owner, legacy)
        own = await _upload(db_session, member, legacy)

        response = await self._post(client, kg_world, audio, [gallery.id, own.id])
        assert response.status_code == 202, response.text
        capture = await db_session.get(Capture, UUID(response.json()["id"]))
        assert capture
        assert capture.illustration_media_ids == [str(gallery.id), str(own.id)]

        story = await draft_module.make_draft(db_session, capture, tidy=empty_tidy)

        rows = (
            (
                await db_session.execute(
                    select(StoryAttachment)
                    .where(StoryAttachment.story_id == story.id)
                    .order_by(StoryAttachment.position)
                )
            )
            .scalars()
            .all()
        )
        assert [(r.media_id, r.role, r.added_by) for r in rows] == [
            (audio.id, "source", member.id),
            (gallery.id, "illustration", member.id),
            (own.id, "illustration", member.id),
        ]

    async def test_no_photos_stores_nothing_extra(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        audio = await _recording(db_session, kg_world.member, kg_world.legacy)
        response = await self._post(client, kg_world, audio, [])
        assert response.status_code == 202, response.text
        capture = await db_session.get(Capture, UUID(response.json()["id"]))
        assert capture and capture.illustration_media_ids is None

    async def test_photo_the_member_may_not_attach_is_refused_and_nothing_stored(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        member, owner, legacy = kg_world.member, kg_world.owner, kg_world.legacy
        audio = await _recording(db_session, member, legacy)
        good = await _gallery_photo(db_session, owner, legacy)
        private = await _upload(db_session, owner, legacy)  # in no gallery
        elsewhere = await _gallery_photo(db_session, owner, kg_world.other_legacy)
        before = await _counts(db_session)

        for bad in (private.id, elsewhere.id, uuid4()):
            response = await self._post(client, kg_world, audio, [good.id, bad])
            assert response.status_code == 422, response.text
            assert await _counts(db_session) == before

        # The recording itself and a capture's page are never illustrations.
        response = await self._post(client, kg_world, audio, [audio.id])
        assert response.status_code == 422
        assert await _counts(db_session) == before

    async def test_more_than_ten_or_repeated_photos_are_refused(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        audio = await _recording(db_session, kg_world.member, kg_world.legacy)
        photo = await _gallery_photo(db_session, kg_world.owner, kg_world.legacy)
        assert (
            await self._post(client, kg_world, audio, [uuid4() for _ in range(11)])
        ).status_code == 422
        assert (
            await self._post(client, kg_world, audio, [photo.id, photo.id])
        ).status_code == 422
        assert await _count(db_session, Capture) == 0

    async def test_photo_deleted_before_the_draft_is_skipped(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        from app.services.capture.tidy import empty_tidy

        member, owner, legacy = kg_world.member, kg_world.owner, kg_world.legacy
        audio = await _recording(db_session, member, legacy)
        doomed = await _gallery_photo(db_session, owner, legacy)
        kept = await _gallery_photo(db_session, owner, legacy)
        response = await self._post(client, kg_world, audio, [doomed.id, kept.id])
        assert response.status_code == 202, response.text
        capture = await db_session.get(Capture, UUID(response.json()["id"]))
        assert capture

        await db_session.delete(doomed)
        await db_session.commit()
        story = await draft_module.make_draft(db_session, capture, tidy=empty_tidy)

        attached = (
            await db_session.execute(
                select(StoryAttachment.media_id, StoryAttachment.role)
                .where(StoryAttachment.story_id == story.id)
                .order_by(StoryAttachment.position)
            )
        ).all()
        assert attached == [(audio.id, "source"), (kept.id, "illustration")]
        await db_session.refresh(capture)
        assert capture.status == "ready" and capture.story_id == story.id

    async def test_photo_no_longer_in_the_gallery_is_skipped(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        from app.services.capture.tidy import empty_tidy

        member, owner, legacy = kg_world.member, kg_world.owner, kg_world.legacy
        audio = await _recording(db_session, member, legacy)
        photo = await _gallery_photo(db_session, owner, legacy)
        response = await self._post(client, kg_world, audio, [photo.id])
        capture = await db_session.get(Capture, UUID(response.json()["id"]))
        assert capture

        await db_session.execute(
            MediaLegacy.__table__.delete().where(MediaLegacy.media_id == photo.id)
        )
        await db_session.commit()
        story = await draft_module.make_draft(db_session, capture, tidy=empty_tidy)

        roles = (
            (
                await db_session.execute(
                    select(StoryAttachment.role).where(
                        StoryAttachment.story_id == story.id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert roles == ["source"]
