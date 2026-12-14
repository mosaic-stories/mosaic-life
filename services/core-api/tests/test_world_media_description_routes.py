"""World ``requestMediaDescription``, ``removeMediaDescription`` and the
description fields of ``getMedia``.

``photo-intake`` design D6, D11 (task 5.3): who may ask, the 202 state, the
429 path, the waiting state with no provider, and who may remove.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.config import get_settings
from app.jobs import claim_next
from app.jobs.worker import JobWorker
from app.models.ai_rate_limit import AIRateLimitEvent
from app.models.associations import MediaLegacy
from app.models.derived_text import KIND_DESCRIPTION, DerivedText
from app.models.job import STATUS_FAILED, STATUS_WAITING, Job
from app.models.legacy import Legacy
from app.models.media import Media
from app.models.user import User
from app.services.photos import describe
from tests.conftest import create_auth_headers_for_user
from tests.photo_details_support import job_sessions
from tests.test_media_access import _legacy, _member, _user

pytestmark = pytest.mark.asyncio

TEXT = "Three people stand by a green truck."


@dataclass
class Scene:
    legacy: Legacy
    other: Legacy  # a second legacy that also holds the photo
    owner: User  # uploader, advocate here
    admin: User  # creator of the legacy
    reader: User  # another advocate
    admirer: User
    outsider: User  # not a member
    elsewhere: User  # admirer here, advocate in `other`

    @property
    def legacy_id(self) -> UUID:
        return _LEGACY_IDS[id(self)]


async def _scene(db: AsyncSession) -> Scene:
    admin = await _user(db, "creator")
    legacy = await _legacy(db, "Describe Legacy", admin)
    other = await _legacy(db, "Other Legacy", await _user(db, "creator2"))
    owner = await _user(db, "owner")
    reader = await _user(db, "reader")
    admirer = await _user(db, "admirer")
    outsider = await _user(db, "outsider")
    elsewhere = await _user(db, "elsewhere")
    await _member(db, legacy, owner, "advocate")
    await _member(db, legacy, reader, "advocate")
    await _member(db, legacy, admirer, "admirer")
    await _member(db, legacy, elsewhere, "admirer")
    await _member(db, other, elsewhere, "advocate")
    await db.commit()
    for user in (owner, admin, reader, admirer, outsider, elsewhere):
        _HEADERS[id(user)] = create_auth_headers_for_user(user)
    scene = Scene(legacy, other, owner, admin, reader, admirer, outsider, elsewhere)
    _LEGACY_IDS[id(scene)] = legacy.id
    return scene


# A refused request rolls back the session the test shares with the app, which
# expires every row the test holds. Headers and ids are read once, up front.
_HEADERS: dict[int, dict[str, str]] = {}
_MEDIA_IDS: dict[int, UUID] = {}
_LEGACY_IDS: dict[int, UUID] = {}


def _h(user: User) -> dict[str, str]:
    return _HEADERS[id(user)]


def _url(scene: Scene, media_id: UUID | str, tail: str = "") -> str:
    return f"/api/world/v1/legacies/{scene.legacy_id}/media/{media_id}{tail}"


async def _photo(
    db: AsyncSession,
    scene: Scene,
    *,
    prepared: bool = True,
    content_type: str = "image/jpeg",
    from_capture: bool = False,
) -> Media:
    now = datetime.now(UTC)
    media = Media(
        owner_id=scene.owner.id,
        filename="p.jpg",
        content_type=content_type,
        size_bytes=1024,
        storage_path=f"users/{scene.owner.id}/{uuid4()}.jpg",
        confirmed_at=now,
        prepared_at=now if prepared else None,
        upload_legacy_id=scene.legacy.id,
        from_capture=from_capture,
    )
    db.add(media)
    await db.flush()
    for legacy in (scene.legacy, scene.other):
        db.add(MediaLegacy(media_id=media.id, legacy_id=legacy.id, role="primary"))
    await db.commit()
    _MEDIA_IDS[id(media)] = media.id
    return media


async def _describe(db: AsyncSession, media: Media, requester: User | None) -> None:
    db.add(
        DerivedText(
            media_id=media.id,
            kind=KIND_DESCRIPTION,
            provider="fake",
            model="fake-haiku",
            requested_by_user_id=requester.id if requester else None,
            text=TEXT,
        )
    )
    await db.commit()


async def _post(
    client: AsyncClient, scene: Scene, user: User, media: Media
) -> Response:
    return await client.post(
        _url(scene, _MEDIA_IDS[id(media)], "/description"), headers=_h(user)
    )


async def _delete(
    client: AsyncClient, scene: Scene, user: User, media: Media
) -> Response:
    return await client.delete(
        _url(scene, _MEDIA_IDS[id(media)], "/description"), headers=_h(user)
    )


async def _get(client: AsyncClient, scene: Scene, user: User, media: Media) -> dict:
    response = await client.get(_url(scene, _MEDIA_IDS[id(media)]), headers=_h(user))
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


async def _jobs(db: AsyncSession) -> list[Job]:
    return list(
        (
            await db.execute(
                select(Job)
                .where(Job.kind == describe.KIND)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )


class TestRequest:
    @pytest.mark.parametrize("who", ["owner", "reader", "admin", "elsewhere"])
    async def test_contributors_and_the_owner_may_ask(
        self, client: AsyncClient, db_session: AsyncSession, who: str
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        user = getattr(scene, who)
        response = await _post(client, scene, user, media)
        assert response.status_code == 202, response.text
        assert response.json() == {"description_status": "queued"}
        assert response.headers["cache-control"] == "private, no-store"
        (job,) = await _jobs(db_session)
        assert job.payload["media_id"] == str(media.id)
        assert job.payload["requested_by_user_id"] == str(user.id)
        assert job.payload["legacy_id"] == str(scene.legacy.id)

    async def test_admirer_is_refused_and_nothing_is_queued(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        response = await _post(client, scene, scene.admirer, media)
        assert response.status_code == 403
        assert await _jobs(db_session) == []

    async def test_non_member_is_refused(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        response = await _post(client, scene, scene.outsider, media)
        assert response.status_code in (403, 404)
        assert await _jobs(db_session) == []

    async def test_asking_twice_returns_the_state_and_queues_one_job(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        first = await _post(client, scene, scene.reader, media)
        second = await _post(client, scene, scene.owner, media)
        assert first.json() == second.json() == {"description_status": "queued"}
        assert len(await _jobs(db_session)) == 1
        counted = await db_session.scalar(select(func.count(AIRateLimitEvent.id)))
        assert counted == 1

    async def test_existing_description_is_returned_not_requested_again(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        await _describe(db_session, media, scene.reader)
        response = await _post(client, scene, scene.owner, media)
        assert response.status_code == 202
        assert response.json() == {"description_status": "ready"}
        assert await _jobs(db_session) == []

    async def test_a_failed_request_is_asked_again(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        await _post(client, scene, scene.reader, media)
        (job,) = await _jobs(db_session)
        job.status = STATUS_FAILED
        await db_session.commit()
        body = await _get(client, scene, scene.reader, media)
        assert body["description_status"] == "failed"
        assert body["can_describe"] is True
        again = await _post(client, scene, scene.reader, media)
        assert again.json() == {"description_status": "queued"}

    async def test_asking_again_after_removal_queues_a_new_job(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        await _describe(db_session, media, scene.reader)
        assert (await _delete(client, scene, scene.owner, media)).status_code == 204
        response = await _post(client, scene, scene.reader, media)
        assert response.json() == {"description_status": "queued"}

    async def test_held_back_photo(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene, prepared=False)
        # Others get 404 as everywhere; the owner gets 409 until it is prepared.
        for user in (scene.reader, scene.admirer):
            assert (await _post(client, scene, user, media)).status_code == 404
        assert (await _post(client, scene, scene.owner, media)).status_code == 409
        assert await _jobs(db_session) == []
        body = await _get(client, scene, scene.owner, media)
        assert body["can_describe"] is False

    async def test_recording_and_captured_page_are_409(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        audio = await _photo(db_session, scene, content_type="audio/webm")
        page = await _photo(db_session, scene, from_capture=True)
        for media in (audio, page):
            assert (await _post(client, scene, scene.owner, media)).status_code == 409
            assert (await _get(client, scene, scene.owner, media))[
                "can_describe"
            ] is False

    async def test_unknown_media_is_404(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        response = await client.post(
            _url(scene, uuid4(), "/description"), headers=_h(scene.owner)
        )
        assert response.status_code == 404

    async def test_over_the_limit_is_429_with_retry_after(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(describe, "PHOTO_DESCRIBE", [(3600, 1)])
        scene = await _scene(db_session)
        first = await _photo(db_session, scene)
        second = await _photo(db_session, scene)
        assert (await _post(client, scene, scene.reader, first)).status_code == 202
        response = await _post(client, scene, scene.reader, second)
        assert response.status_code == 429
        assert int(response.headers["retry-after"]) > 0
        assert len(await _jobs(db_session)) == 1
        # Asking about the photo already on its way is not counted.
        again = await _post(client, scene, scene.reader, first)
        assert again.status_code == 202
        # Another member has their own allowance.
        other = await _post(client, scene, scene.owner, second)
        assert other.status_code == 202

    async def test_waits_with_no_provider_and_the_photo_is_unaffected(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        db_engine: AsyncEngine,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(get_settings(), "page_reading_enabled", False)
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        assert (await _post(client, scene, scene.reader, media)).status_code == 202

        sessions = job_sessions(db_engine)
        worker = JobWorker(
            session_factory=sessions,
            idle_sleep_seconds=0.01,
            heartbeat_seconds=60,
            grace_seconds=0.05,
            concurrency=1,
            worker_id="describe-routes:1:cafecafe",
        )
        job = await claim_next("describe-routes:1:cafecafe", session_factory=sessions)
        assert job is not None
        await worker.run_job(job)
        (row,) = await _jobs(db_session)
        assert row.status == STATUS_WAITING

        body = await _get(client, scene, scene.reader, media)
        assert body["description_status"] == "waiting"
        assert body["can_describe"] is False
        assert body["can_remove_description"] is False
        assert body["preparing"] is False
        # Asking while waiting returns the state and queues nothing more.
        again = await _post(client, scene, scene.reader, media)
        assert again.json() == {"description_status": "waiting"}
        assert len(await _jobs(db_session)) == 1


class TestRemove:
    async def test_the_requester_may_remove(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        await _describe(db_session, media, scene.reader)
        assert (await _delete(client, scene, scene.reader, media)).status_code == 204
        assert await db_session.scalar(select(func.count(DerivedText.id))) == 0

    async def test_the_owner_may_remove_anyones(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        await _describe(db_session, media, scene.reader)
        assert (await _delete(client, scene, scene.owner, media)).status_code == 204
        assert await db_session.scalar(select(func.count(DerivedText.id))) == 0

    async def test_a_third_member_is_refused(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        await _describe(db_session, media, scene.reader)
        for user in (scene.admin, scene.admirer, scene.elsewhere):
            response = await _delete(client, scene, user, media)
            assert response.status_code == 403
        assert await db_session.scalar(select(func.count(DerivedText.id))) == 1

    async def test_non_member_is_refused(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        await _describe(db_session, media, scene.reader)
        response = await _delete(client, scene, scene.outsider, media)
        assert response.status_code in (403, 404)
        assert await db_session.scalar(select(func.count(DerivedText.id))) == 1

    async def test_removing_when_there_is_none_is_404(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        assert (await _delete(client, scene, scene.owner, media)).status_code == 404

    async def test_a_deleted_requester_leaves_only_the_owner_able_to_remove(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        await _describe(db_session, media, None)
        assert (await _delete(client, scene, scene.reader, media)).status_code == 403
        assert (await _delete(client, scene, scene.owner, media)).status_code == 204


class TestGetMediaFields:
    async def test_fields_per_role_with_no_description(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        expected = {
            "owner": True,
            "reader": True,
            "admin": True,
            "elsewhere": True,  # advocate in another legacy holding the photo
            "admirer": False,
        }
        for who, can in expected.items():
            body = await _get(client, scene, getattr(scene, who), media)
            assert body["description_status"] == "none", who
            assert body["can_describe"] is can, who
            assert body["can_remove_description"] is False, who

    async def test_fields_per_role_with_a_description(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        await _describe(db_session, media, scene.reader)
        expected = {
            "owner": True,
            "reader": True,
            "admin": False,
            "admirer": False,
            "elsewhere": False,
        }
        for who, can_remove in expected.items():
            body = await _get(client, scene, getattr(scene, who), media)
            assert body["description_status"] == "ready", who
            assert body["can_describe"] is False, who
            assert body["can_remove_description"] is can_remove, who

    async def test_description_is_readable_through_the_derived_text_read(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        await _describe(db_session, media, scene.reader)
        response = await client.get(
            _url(scene, _MEDIA_IDS[id(media)], "/derived-texts"),
            headers=_h(scene.admirer),
        )
        assert response.status_code == 200, response.text
        (item,) = response.json()
        assert item["kind"] == "description"
        assert item["text"] == TEXT
