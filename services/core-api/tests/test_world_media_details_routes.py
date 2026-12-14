"""World ``getMedia``, ``updateMediaDetails`` and ``retryMediaPreparation``.

``photo-intake`` design D4, D5, D11 (task 4.1): a photo's details, its
uploader-only preparation state and suggestions, and the uploader's retry.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.models.associations import MediaLegacy
from app.models.job import STATUS_FAILED, STATUS_QUEUED, STATUS_RUNNING, Job
from app.models.legacy import Legacy
from app.models.media import Media
from app.models.user import User
from app.models.world import WorldChange
from app.services.photos.queue import PHOTO_DETAILS_KIND, queue_photo_details
from tests.conftest import create_auth_headers_for_user
from tests.photo_details_support import run_photo_details, use_photo_storage
from tests.test_media_access import _legacy, _member, _user
from tests.world_tripwire import WorldTripwire

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("media_tripwire")]

_WIRE: list[WorldTripwire] = []


@pytest.fixture(autouse=True)
def _wire(media_tripwire: WorldTripwire) -> None:
    _WIRE[:] = [media_tripwire]


def _seed() -> Any:
    return _WIRE[0].paused()


@dataclass
class Scene:
    legacy: Legacy
    owner: User  # the uploader, advocate
    reader: User  # another advocate
    admirer: User
    outsider: User  # not a member


async def _scene(db: AsyncSession) -> Scene:
    with _seed():
        creator = await _user(db, "creator")
        legacy = await _legacy(db, "Details Legacy", creator)
        owner = await _user(db, "owner")
        reader = await _user(db, "reader")
        admirer = await _user(db, "admirer")
        outsider = await _user(db, "outsider")
        await _member(db, legacy, owner, "advocate")
        await _member(db, legacy, reader, "advocate")
        await _member(db, legacy, admirer, "admirer")
        await db.commit()
    return Scene(legacy, owner, reader, admirer, outsider)


def _h(user: User) -> dict[str, str]:
    return create_auth_headers_for_user(user)


def _url(scene: Scene, media_id: UUID | str, tail: str = "") -> str:
    return f"/api/world/v1/legacies/{scene.legacy.id}/media/{media_id}{tail}"


async def _photo(
    db: AsyncSession,
    scene: Scene,
    *,
    prepared: bool = True,
    taken_on: date | None = date(2018, 7, 14),
    place: str | None = "near Dayton, Ohio, United States",
    gallery: bool = True,
    job_status: str | None = None,
) -> Media:
    with _seed():
        now = datetime.now(UTC)
        media = Media(
            owner_id=scene.owner.id,
            filename="p.jpg",
            content_type="image/jpeg",
            size_bytes=1024,
            storage_path=f"users/{scene.owner.id}/{uuid4()}.jpg",
            confirmed_at=now,
            prepared_at=now if prepared else None,
            upload_legacy_id=scene.legacy.id,
            suggested_taken_on=taken_on,
            suggested_place=place,
        )
        db.add(media)
        await db.flush()
        if gallery:
            db.add(
                MediaLegacy(
                    media_id=media.id,
                    legacy_id=scene.legacy.id,
                    role="primary",
                    position=0,
                )
            )
        if job_status is not None:
            job = await queue_photo_details(db, media)
            job.status = job_status
        await db.commit()
    return media


async def _job(db: AsyncSession, media_id: UUID) -> Job:
    row = (
        await db.execute(
            select(Job)
            .where(
                Job.kind == PHOTO_DETAILS_KIND,
                Job.payload["media_id"].as_string() == str(media_id),
            )
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    return row


async def _reload(db: AsyncSession, media_id: UUID) -> Media:
    return (
        await db.execute(
            select(Media)
            .where(Media.id == media_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _kinds(db: AsyncSession, scene: Scene) -> list[str]:
    rows = await db.execute(
        select(WorldChange.kind).where(WorldChange.legacy_id == scene.legacy.id)
    )
    return list(rows.scalars().all())


async def _get(client: AsyncClient, scene: Scene, user: User, media: Media) -> Response:
    return await client.get(_url(scene, media.id), headers=_h(user))


class TestGetMedia:
    async def test_uploader_sees_suggestions(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        response = await _get(client, scene, scene.owner, media)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "private, no-store"
        body = response.json()
        assert body["id"] == str(media.id)
        assert body["preparing"] is False
        assert body["preparation_failed"] is False
        assert body["suggestions"] == {
            "taken_on": "2018-07-14",
            "place": "near Dayton, Ohio, United States",
        }
        assert body["in_gallery"] is True

    async def test_only_the_suggestions_that_exist_are_sent(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene, place=None)
        body = (await _get(client, scene, scene.owner, media)).json()
        assert body["suggestions"] == {"taken_on": "2018-07-14"}
        bare = await _photo(db_session, scene, taken_on=None, place=None)
        assert (
            "suggestions" not in (await _get(client, scene, scene.owner, bare)).json()
        )

    async def test_others_never_see_suggestions(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        for user in (scene.reader, scene.admirer):
            response = await _get(client, scene, user, media)
            assert response.status_code == 200
            body = response.json()
            assert "suggestions" not in body
            assert "preparation_failed" not in body
            assert body["preparing"] is False
            assert "Dayton" not in response.text
            assert "2018-07-14" not in response.text

    async def test_non_member_is_refused(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        response = await _get(client, scene, scene.outsider, media)
        assert response.status_code in (403, 404)
        assert "Dayton" not in response.text

    async def test_held_back_photo_is_404_for_everyone_but_the_uploader(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene, prepared=False, job_status="queued")
        for user in (scene.reader, scene.admirer, scene.outsider):
            response = await _get(client, scene, user, media)
            assert response.status_code in (403, 404)
            assert "Dayton" not in response.text
        for user in (scene.reader, scene.admirer):
            assert (await _get(client, scene, user, media)).status_code == 404

        body = (await _get(client, scene, scene.owner, media)).json()
        assert body["preparing"] is True
        assert body["preparation_failed"] is False
        assert body["suggestions"]["place"] == "near Dayton, Ohio, United States"

    async def test_preparation_failed_is_reported_to_the_uploader(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(
            db_session, scene, prepared=False, job_status=STATUS_FAILED
        )
        body = (await _get(client, scene, scene.owner, media)).json()
        assert body["preparing"] is True
        assert body["preparation_failed"] is True

    async def test_unknown_media_and_other_legacy_are_404(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        missing = await client.get(_url(scene, uuid4()), headers=_h(scene.owner))
        assert missing.status_code == 404
        # Not in this legacy's gallery and not started here.
        other = await _photo(db_session, scene, gallery=False)
        with _seed():
            await db_session.execute(
                update(Media).where(Media.id == other.id).values(upload_legacy_id=None)
            )
            await db_session.commit()
        assert (await _get(client, scene, scene.owner, other)).status_code == 404
        assert (await _get(client, scene, scene.owner, media)).status_code == 200

    async def test_uploader_reads_a_photo_outside_the_gallery(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene, gallery=False)
        body = (await _get(client, scene, scene.owner, media)).json()
        assert body["in_gallery"] is False
        assert (await _get(client, scene, scene.reader, media)).status_code == 404


class TestUpdateDetails:
    async def test_using_a_suggestion_writes_it_and_clears_it(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        response = await client.patch(
            _url(scene, media.id, "/details"),
            json={"date_taken": "14 July 2018", "dismiss": ["taken_on"]},
            headers=_h(scene.owner),
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["date_taken"] == "14 July 2018"
        assert body["suggestions"] == {"place": "near Dayton, Ohio, United States"}
        row = await _reload(db_session, media.id)
        assert row.date_taken == "14 July 2018"
        assert row.suggested_taken_on is None
        assert row.suggested_place == "near Dayton, Ohio, United States"
        assert "media.updated" in await _kinds(db_session, scene)

        # Everyone who can see the photo now sees the date, and no suggestion.
        seen = (await _get(client, scene, scene.reader, media)).json()
        assert seen["date_taken"] == "14 July 2018"
        assert "suggestions" not in seen

    async def test_dismissing_both_removes_them_for_good(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        response = await client.patch(
            _url(scene, media.id, "/details"),
            json={"dismiss": ["taken_on", "place"]},
            headers=_h(scene.owner),
        )
        assert response.status_code == 200
        body = response.json()
        assert "suggestions" not in body
        assert body["date_taken"] is None
        row = await _reload(db_session, media.id)
        assert row.suggested_taken_on is None
        assert row.suggested_place is None
        assert row.date_taken is None
        # A dismissal alone changes nothing members can see.
        assert "media.updated" not in await _kinds(db_session, scene)
        assert (
            "suggestions" not in (await _get(client, scene, scene.owner, media)).json()
        )

    async def test_only_the_fields_sent_change(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        await client.patch(
            _url(scene, media.id, "/details"),
            json={"caption": "Picnic", "location": "Dayton"},
            headers=_h(scene.owner),
        )
        await client.patch(
            _url(scene, media.id, "/details"),
            json={"caption": None},
            headers=_h(scene.owner),
        )
        row = await _reload(db_session, media.id)
        assert row.caption is None
        assert row.location == "Dayton"
        # The suggestions were not touched.
        assert row.suggested_taken_on == date(2018, 7, 14)

    async def test_another_member_may_edit_but_not_dismiss(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        edited = await client.patch(
            _url(scene, media.id, "/details"),
            json={"caption": "Our picnic"},
            headers=_h(scene.reader),
        )
        assert edited.status_code == 200, edited.text
        assert "suggestions" not in edited.json()
        assert "media.updated" in await _kinds(db_session, scene)

        for user in (scene.reader, scene.admirer):
            refused = await client.patch(
                _url(scene, media.id, "/details"),
                json={"dismiss": ["taken_on"]},
                headers=_h(user),
            )
            assert refused.status_code == 403
        row = await _reload(db_session, media.id)
        assert row.suggested_taken_on == date(2018, 7, 14)
        assert row.caption == "Our picnic"

    async def test_held_back_photo_is_404_to_others_and_notes_nothing(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene, prepared=False, job_status="queued")
        refused = await client.patch(
            _url(scene, media.id, "/details"),
            json={"caption": "Too soon"},
            headers=_h(scene.reader),
        )
        assert refused.status_code == 404
        assert (await _reload(db_session, media.id)).caption is None

        # The uploader may edit it, and nothing is announced before release.
        ok = await client.patch(
            _url(scene, media.id, "/details"),
            json={"caption": "Mine", "dismiss": ["place"]},
            headers=_h(scene.owner),
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["preparing"] is True
        assert await _kinds(db_session, scene) == []

    async def test_non_member_is_refused(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        refused = await client.patch(
            _url(scene, media.id, "/details"),
            json={"caption": "x"},
            headers=_h(scene.outsider),
        )
        assert refused.status_code in (403, 404)
        assert (await _reload(db_session, media.id)).caption is None

    async def test_invalid_dismiss_value_is_422(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene)
        response = await client.patch(
            _url(scene, media.id, "/details"),
            json={"dismiss": ["coordinates"]},
            headers=_h(scene.owner),
        )
        assert response.status_code == 422


class TestRetryPreparation:
    async def test_failed_photo_is_requeued_and_released(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        db_engine: AsyncEngine,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        use_photo_storage(monkeypatch)
        scene = await _scene(db_session)
        media = await _photo(
            db_session, scene, prepared=False, job_status=STATUS_FAILED
        )
        assert (await _get(client, scene, scene.reader, media)).status_code == 404

        response = await client.post(
            _url(scene, media.id, "/preparation"), headers=_h(scene.owner)
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["preparing"] is True
        assert body["preparation_failed"] is False
        assert (await _job(db_session, media.id)).status == STATUS_QUEUED

        assert len(await run_photo_details(db_engine, refresh=db_session)) == 1
        assert (await _get(client, scene, scene.reader, media)).status_code == 200
        released = (await _get(client, scene, scene.owner, media)).json()
        assert released["preparing"] is False
        assert "media.created" in await _kinds(db_session, scene)

    async def test_held_back_photo_with_no_job_gets_one(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        media = await _photo(db_session, scene, prepared=False)
        body = (await _get(client, scene, scene.owner, media)).json()
        assert body["preparation_failed"] is True

        response = await client.post(
            _url(scene, media.id, "/preparation"), headers=_h(scene.owner)
        )
        assert response.status_code == 200, response.text
        assert (await _job(db_session, media.id)).status == STATUS_QUEUED
        assert response.json()["preparation_failed"] is False

    async def test_409_unless_preparation_failed(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        prepared = await _photo(db_session, scene)
        queued = await _photo(db_session, scene, prepared=False, job_status="queued")
        running = await _photo(
            db_session, scene, prepared=False, job_status=STATUS_RUNNING
        )
        for media in (prepared, queued, running):
            response = await client.post(
                _url(scene, media.id, "/preparation"), headers=_h(scene.owner)
            )
            assert response.status_code == 409, response.text
        assert (await _job(db_session, queued.id)).status == STATUS_QUEUED
        assert (await _job(db_session, running.id)).status == STATUS_RUNNING

    async def test_only_the_uploader(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        scene = await _scene(db_session)
        prepared = await _photo(db_session, scene)
        failed = await _photo(
            db_session, scene, prepared=False, job_status=STATUS_FAILED
        )
        # A reader of a visible photo: forbidden. Of a held-back one: not found.
        forbidden = await client.post(
            _url(scene, prepared.id, "/preparation"), headers=_h(scene.reader)
        )
        assert forbidden.status_code == 403
        hidden = await client.post(
            _url(scene, failed.id, "/preparation"), headers=_h(scene.reader)
        )
        assert hidden.status_code == 404
        outsider = await client.post(
            _url(scene, failed.id, "/preparation"), headers=_h(scene.outsider)
        )
        assert outsider.status_code in (403, 404)
        assert (await _job(db_session, failed.id)).status == STATUS_FAILED


class TestSnapshotPreparing:
    async def test_preparing_is_for_the_uploader_only(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        db_engine: AsyncEngine,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        use_photo_storage(monkeypatch)
        scene = await _scene(db_session)
        media = await _photo(db_session, scene, prepared=False, job_status="queued")
        done = await _photo(db_session, scene)
        world = f"/api/world/v1/legacies/{scene.legacy.id}/world"

        mine = (await client.get(world, headers=_h(scene.owner))).json()["media"]
        by_id = {m["id"]: m for m in mine}
        assert by_id[str(media.id)]["preparing"] is True
        assert by_id[str(done.id)]["preparing"] is False

        theirs = (await client.get(world, headers=_h(scene.reader))).json()["media"]
        assert [m["id"] for m in theirs] == [str(done.id)]
        assert theirs[0]["preparing"] is False

        await run_photo_details(db_engine, refresh=db_session)
        after = (await client.get(world, headers=_h(scene.reader))).json()["media"]
        assert {m["id"] for m in after} == {str(media.id), str(done.id)}
        assert all(m["preparing"] is False for m in after)
        mine = (await client.get(world, headers=_h(scene.owner))).json()["media"]
        assert all(m["preparing"] is False for m in mine)
