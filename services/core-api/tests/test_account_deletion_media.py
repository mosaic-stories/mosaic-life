"""Media files leave with the account, and with an individual withdrawal.

story-attachments D8 and the ``media-access`` requirement "A member's files
leave with their account": the deleting transaction persists one cleanup row
per storage key, removal is attempted after commit, a storage failure is
counted and kept for retry without failing the deletion, and an interrupted
attempt can be resumed. The account deletion removes media through the users
cascade, a bulk path the tripwire cannot see, so its change-log notes are
tested directly here.
"""

from __future__ import annotations

import asyncio
from typing import cast
from uuid import UUID

import pytest
from prometheus_client import REGISTRY
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.storage import StorageAdapter
from app.models.legacy import Legacy
from app.models.media import Media
from app.models.media_storage_cleanup import MediaStorageCleanup
from app.models.user import User
from app.models.world import WorldChange, WorldHead
from app.services import media as media_service
from app.services import settings as settings_service
from app.services.knowledge_read import KnowledgeAccess
from app.services.media_storage_cleanup import (
    CleanupResult,
    drain_storage_cleanup,
    enqueue_storage_cleanup,
)
from app.services import media_storage_cleanup as cleanup_service
from app.services.world_snapshot import changes_since
from tests.test_knowledge_ownership import _delete_account, enforce_foreign_keys  # noqa: F401
from tests.test_media_access import _attach, _legacy, _media, _member, _story, _user
from tests.world_tripwire import WorldTripwire

pytestmark = pytest.mark.asyncio


class _Storage:
    """In-memory storage double: holds keys, and can fail chosen deletes."""

    def __init__(self, files: set[str], failing: set[str] | None = None) -> None:
        self.files = set(files)
        self.failing = set(failing or ())
        self.delete_calls: list[str] = []

    def delete_file(self, path: str) -> None:
        self.delete_calls.append(path)
        if path in self.failing:
            raise RuntimeError("storage unavailable")
        # Deleting an absent object succeeds, as in S3 and the local adapter.
        self.files.discard(path)


def _adapter(storage: _Storage) -> StorageAdapter:
    return cast(StorageAdapter, storage)


def _failures() -> float:
    return REGISTRY.get_sample_value("core_api_media_file_delete_failures_total") or 0.0


async def _pending(db: AsyncSession) -> dict[str, int]:
    rows = await db.execute(
        select(MediaStorageCleanup.storage_path, MediaStorageCleanup.attempts)
    )
    return {path: attempts for path, attempts in rows.all()}


async def _media_log(db: AsyncSession, legacy_id: UUID) -> list[tuple[str, UUID]]:
    rows = await db.execute(
        select(WorldChange.kind, WorldChange.ref_id)
        .where(WorldChange.legacy_id == legacy_id, WorldChange.ref_type == "media")
        .order_by(WorldChange.id)
    )
    return [(kind, ref_id) for kind, ref_id in rows.all()]


async def _media_exists(db: AsyncSession, media_id: UUID) -> bool:
    return (
        await db.execute(select(Media.id).where(Media.id == media_id))
    ).scalar_one_or_none() is not None


async def _owner_with_two_photos(
    db: AsyncSession,
) -> tuple[User, User, Legacy, Media, Media]:
    """A stays as creator of the legacy; B owns two gallery photos in it."""
    keeper = await _user(db, "keeper")
    leaver = await _user(db, "leaver")
    legacy = await _legacy(db, "Kept", keeper)
    await _member(db, legacy, leaver, "advocate")
    first = await _media(db, leaver, galleries=(legacy,))
    second = await _media(db, leaver, galleries=(legacy,))
    await db.commit()
    return keeper, leaver, legacy, first, second


@pytest.fixture
def storage(monkeypatch: pytest.MonkeyPatch) -> _Storage:
    """The double both deletion paths reach through ``get_storage_adapter``."""
    double = _Storage(set())
    monkeypatch.setattr(settings_service, "get_storage_adapter", lambda: double)
    monkeypatch.setattr(media_service, "get_storage_adapter", lambda: double)
    return double


class TestAccountDeletion:
    async def test_files_are_deleted_and_cleanup_acknowledged(
        self,
        enforce_foreign_keys: None,  # noqa: F811
        db_session: AsyncSession,
        storage: _Storage,
    ) -> None:
        _, leaver, _, first, second = await _owner_with_two_photos(db_session)
        pending = await _media(db_session, leaver, confirmed=False)
        await db_session.commit()
        paths = {first.storage_path, second.storage_path, pending.storage_path}
        storage.files |= paths | {"user/someone-else/kept.jpg"}
        ids = (first.id, second.id, pending.id)

        await _delete_account(db_session, leaver.id)

        for media_id in ids:
            assert not await _media_exists(db_session, media_id)
        # Every stored file goes, the unconfirmed upload's too.
        assert storage.files == {"user/someone-else/kept.jpg"}
        assert sorted(storage.delete_calls) == sorted(paths)
        assert await _pending(db_session) == {}

    async def test_removed_media_noted_in_every_legacy_that_shows_it(
        self,
        enforce_foreign_keys: None,  # noqa: F811
        db_session: AsyncSession,
        storage: _Storage,
    ) -> None:
        keeper = await _user(db_session, "keeper")
        leaver = await _user(db_session, "leaver")
        gallery_legacy = await _legacy(db_session, "Gallery", keeper)
        story_legacy = await _legacy(db_session, "Stories", keeper)
        own_legacy = await _legacy(db_session, "Own", leaver)  # goes with B
        for legacy in (gallery_legacy, story_legacy):
            await _member(db_session, legacy, leaver, "advocate")
        in_gallery = await _media(db_session, leaver, galleries=(gallery_legacy,))
        unconfirmed = await _media(
            db_session, leaver, galleries=(gallery_legacy,), confirmed=False
        )
        # Attached to another member's story: under D2 (a) the service cannot
        # make this, but the deletion must not assume it away.
        on_other_story = await _media(db_session, leaver)
        other_story = await _story(db_session, author=keeper, legacy=story_legacy)
        await _attach(db_session, other_story, on_other_story, added_by=keeper)
        in_own_legacy = await _media(db_session, leaver, galleries=(own_legacy,))
        await db_session.commit()
        ids = {
            "in_gallery": in_gallery.id,
            "unconfirmed": unconfirmed.id,
            "on_other_story": on_other_story.id,
            "in_own_legacy": in_own_legacy.id,
        }
        gallery_id, story_legacy_id, own_id = (
            gallery_legacy.id,
            story_legacy.id,
            own_legacy.id,
        )
        keeper_id = keeper.id
        head_before = (
            await db_session.execute(
                select(func.coalesce(func.max(WorldHead.version), 0)).where(
                    WorldHead.legacy_id == gallery_id
                )
            )
        ).scalar_one()

        await _delete_account(db_session, leaver.id)

        # Unconfirmed uploads were never visible, so they are not noted.
        assert await _media_log(db_session, gallery_id) == [
            ("media.removed", ids["in_gallery"])
        ]
        assert await _media_log(db_session, story_legacy_id) == [
            ("media.removed", ids["on_other_story"])
        ]
        # The legacy the account created went with it: nothing recorded.
        assert await _media_log(db_session, own_id) == []

        # The remaining member's incremental sync names the removed photo.
        changed = await changes_since(
            db_session,
            KnowledgeAccess(
                user_id=keeper_id, legacy_id=gallery_id, role="creator", can_review=True
            ),
            head_before,
        )
        assert ids["in_gallery"] in changed.media
        assert ids["unconfirmed"] not in changed.media

    async def test_failing_delete_completes_the_deletion_and_is_counted(
        self,
        enforce_foreign_keys: None,  # noqa: F811
        db_session: AsyncSession,
        storage: _Storage,
    ) -> None:
        _, leaver, _, first, second = await _owner_with_two_photos(db_session)
        storage.files |= {first.storage_path, second.storage_path}
        storage.failing = {second.storage_path}
        leaver_id, first_path, second_path = (
            leaver.id,
            first.storage_path,
            second.storage_path,
        )
        failures_before = _failures()

        await _delete_account(db_session, leaver_id)

        assert (
            await db_session.execute(select(User).where(User.id == leaver_id))
        ).scalar_one_or_none() is None
        assert _failures() == failures_before + 1
        assert storage.files == {second_path}
        # The failed key stays pending, with the attempt recorded.
        assert await _pending(db_session) == {second_path: 1}
        assert first_path not in await _pending(db_session)

        # A later attempt with storage back completes it.
        storage.failing.clear()
        result = await drain_storage_cleanup(db_session, _adapter(storage))
        assert result == CleanupResult(deleted=1, failed=0)
        assert storage.files == set()
        assert await _pending(db_session) == {}

    async def test_unavailable_storage_completes_the_deletion(
        self,
        enforce_foreign_keys: None,  # noqa: F811
        db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _, leaver, _, first, second = await _owner_with_two_photos(db_session)
        paths = {first.storage_path, second.storage_path}
        leaver_id = leaver.id

        def broken() -> StorageAdapter:
            raise ValueError("S3_MEDIA_BUCKET required")

        monkeypatch.setattr(settings_service, "get_storage_adapter", broken)
        failures_before = _failures()

        await _delete_account(db_session, leaver_id)

        assert (
            await db_session.execute(select(User).where(User.id == leaver_id))
        ).scalar_one_or_none() is None
        assert _failures() == failures_before + 2
        assert set(await _pending(db_session)) == paths

    async def test_interrupted_cleanup_resumes_after_restart(
        self,
        enforce_foreign_keys: None,  # noqa: F811
        db_session: AsyncSession,
        storage: _Storage,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _, leaver, _, first, second = await _owner_with_two_photos(db_session)
        paths = {first.storage_path, second.storage_path}
        storage.files |= paths
        leaver_id, media_ids = leaver.id, (first.id, second.id)

        async def stopped(*args: object, **kwargs: object) -> CleanupResult:
            # The process stops after the commit, before touching storage.
            return CleanupResult()

        monkeypatch.setattr(settings_service, "attempt_storage_cleanup", stopped)

        await _delete_account(db_session, leaver_id)

        # The deletion is durable and the work is recorded; nothing points at
        # the files any more, so no application read can reach them.
        assert (
            await db_session.execute(select(User).where(User.id == leaver_id))
        ).scalar_one_or_none() is None
        for media_id in media_ids:
            assert not await _media_exists(db_session, media_id)
        assert await _pending(db_session) == {path: 0 for path in paths}
        assert storage.files == paths

        # After restart the worker drains it, and a repeat is a no-op.
        first_run = await drain_storage_cleanup(db_session, _adapter(storage))
        assert first_run == CleanupResult(deleted=2, failed=0)
        assert storage.files == set()
        assert await _pending(db_session) == {}
        second_run = await drain_storage_cleanup(db_session, _adapter(storage))
        assert second_run == CleanupResult()
        assert (
            await db_session.execute(select(User).where(User.id == leaver_id))
        ).scalar_one_or_none() is None


class TestDrain:
    async def test_startup_worker_drains_pending_rows_and_stops(
        self,
        db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        storage = _Storage(set())

        class _SessionContext:
            async def __aenter__(self) -> AsyncSession:
                return db_session

            async def __aexit__(self, *_args: object) -> bool:
                return False

        stop_event = asyncio.Event()
        limits: list[int | None] = []

        async def drain(
            db: AsyncSession,
            adapter: StorageAdapter,
            paths: object = None,
            *,
            limit: int | None = None,
        ) -> CleanupResult:
            assert db is db_session
            assert adapter is _adapter(storage)
            limits.append(limit)
            stop_event.set()
            return CleanupResult(deleted=0, failed=1)

        monkeypatch.setattr(
            cleanup_service, "get_storage_adapter", lambda: _adapter(storage)
        )
        monkeypatch.setattr(
            cleanup_service,
            "get_async_session_factory",
            lambda: lambda: _SessionContext(),
        )
        monkeypatch.setattr(cleanup_service, "drain_storage_cleanup", drain)

        await cleanup_service.run_storage_cleanup_worker(stop_event)

        assert limits == [cleanup_service.CLEANUP_BATCH_LIMIT]

    async def test_repeated_attempts_against_the_same_key_are_idempotent(
        self, db_session: AsyncSession
    ) -> None:
        storage = _Storage({"user/a/1.jpg", "user/a/2.jpg"})
        await enqueue_storage_cleanup(db_session, ["user/a/1.jpg"])
        await enqueue_storage_cleanup(db_session, ["user/a/1.jpg", "user/a/2.jpg"])
        await db_session.commit()
        await enqueue_storage_cleanup(db_session, ["user/a/1.jpg"])
        await db_session.commit()
        assert await _pending(db_session) == {"user/a/1.jpg": 0, "user/a/2.jpg": 0}

        # Limited to one key: the other stays pending.
        only_first = await drain_storage_cleanup(
            db_session, _adapter(storage), ["user/a/1.jpg"]
        )
        assert only_first == CleanupResult(deleted=1)
        assert await _pending(db_session) == {"user/a/2.jpg": 0}
        assert storage.files == {"user/a/2.jpg"}

        # The same key again: nothing pending for it, no storage call.
        again = await drain_storage_cleanup(
            db_session, _adapter(storage), ["user/a/1.jpg"]
        )
        assert again == CleanupResult()
        assert storage.delete_calls == ["user/a/1.jpg"]

    async def test_absent_object_counts_as_cleaned(
        self, db_session: AsyncSession
    ) -> None:
        storage = _Storage(set())
        await enqueue_storage_cleanup(db_session, ["user/a/gone.jpg"])
        await db_session.commit()

        result = await drain_storage_cleanup(db_session, _adapter(storage))

        assert result == CleanupResult(deleted=1)
        assert await _pending(db_session) == {}

    async def test_failures_accumulate_attempts_until_success(
        self, db_session: AsyncSession
    ) -> None:
        storage = _Storage({"user/a/1.jpg"}, failing={"user/a/1.jpg"})
        await enqueue_storage_cleanup(db_session, ["user/a/1.jpg"])
        await db_session.commit()
        failures_before = _failures()

        for _ in range(2):
            result = await drain_storage_cleanup(db_session, _adapter(storage))
            assert result == CleanupResult(failed=1)
        assert await _pending(db_session) == {"user/a/1.jpg": 2}
        assert _failures() == failures_before + 2

        storage.failing.clear()
        assert await drain_storage_cleanup(
            db_session, _adapter(storage)
        ) == CleanupResult(deleted=1)
        assert await _pending(db_session) == {}


class TestIndividualWithdrawal:
    async def _scene(self, db: AsyncSession) -> tuple[User, Legacy, Media]:
        creator = await _user(db, "creator")
        owner = await _user(db, "owner")
        legacy = await _legacy(db, "Gallery", creator)
        await _member(db, legacy, owner, "advocate")
        media = await _media(db, owner, galleries=(legacy,))
        await db.commit()
        return owner, legacy, media

    async def test_delete_removes_the_file_after_commit(
        self,
        db_session: AsyncSession,
        storage: _Storage,
        media_tripwire: WorldTripwire,
    ) -> None:
        with media_tripwire.paused():
            owner, legacy, media = await self._scene(db_session)
        storage.files.add(media.storage_path)
        media_id = media.id

        result = await media_service.delete_media(db_session, owner.id, media_id)

        assert result == {"filename": "photo.jpg"}
        assert storage.files == set()
        assert await _pending(db_session) == {}
        assert not await _media_exists(db_session, media_id)
        assert await _media_log(db_session, legacy.id) == [("media.removed", media_id)]

    async def test_failing_delete_still_withdraws_and_keeps_cleanup(
        self,
        db_session: AsyncSession,
        storage: _Storage,
        media_tripwire: WorldTripwire,
    ) -> None:
        with media_tripwire.paused():
            owner, _, media = await self._scene(db_session)
        path, media_id = media.storage_path, media.id
        storage.files.add(path)
        storage.failing.add(path)
        failures_before = _failures()

        await media_service.delete_media(db_session, owner.id, media_id)

        assert not await _media_exists(db_session, media_id)
        assert _failures() == failures_before + 1
        assert await _pending(db_session) == {path: 1}
        assert storage.files == {path}

    async def test_interrupted_withdrawal_resumes(
        self,
        db_session: AsyncSession,
        storage: _Storage,
        media_tripwire: WorldTripwire,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        with media_tripwire.paused():
            owner, _, media = await self._scene(db_session)
        path, media_id = media.storage_path, media.id
        storage.files.add(path)

        async def stopped(*args: object, **kwargs: object) -> CleanupResult:
            return CleanupResult()

        monkeypatch.setattr(media_service, "attempt_storage_cleanup", stopped)

        await media_service.delete_media(db_session, owner.id, media_id)

        assert not await _media_exists(db_session, media_id)
        assert await _pending(db_session) == {path: 0}
        assert storage.files == {path}

        assert await drain_storage_cleanup(
            db_session, _adapter(storage)
        ) == CleanupResult(deleted=1)
        assert (
            await drain_storage_cleanup(db_session, _adapter(storage))
            == CleanupResult()
        )
        assert storage.files == set()
