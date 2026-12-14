"""Running the ``photo.details`` job in tests (photo-intake D4, D5).

An image confirmed with ``confirm_upload`` stays with its owner until the job
runs. Tests that need it visible to others drive the job through the real
worker path (``claim_next`` and ``JobWorker.run_job``) with ``run_photo_details``.
``PhotoStorage`` holds files in memory and serves both the confirm checks and
the job's read and write.
"""

from __future__ import annotations

from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.adapters.storage import ObjectNotFoundError, ObjectTooLargeError
from app.jobs import claim_next
from app.jobs.worker import JobWorker
from app.models.media import Media
from app.services import media as media_service
from app.services.photos import details_job
from tests.services.photo_fixtures import plain_jpeg

WORKER = "photo-test:1:cafecafe"


class PhotoStorage:
    """Files in memory. A path with no file holds a small clean JPEG.

    Seed media rows with ``size_bytes=default_size`` (or ``put`` their file) so
    the confirm step's size check passes.
    """

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.writes: list[str] = []
        self.default = plain_jpeg().data
        self.missing: set[str] = set()
        # Raised by every read while set (a storage outage).
        self.read_error: Exception | None = None
        # Paths whose old versions were purged, and the error a purge raises.
        self.purges: list[str] = []
        self.purge_error: Exception | None = None

    @property
    def default_size(self) -> int:
        return len(self.default)

    def put(self, path: str, data: bytes) -> None:
        self.files[path] = data

    def file_exists(self, path: str) -> bool:
        return path not in self.missing

    def get_file_size(self, path: str) -> int | None:
        if path in self.missing:
            return None
        return len(self.files.get(path, self.default))

    def delete_file(self, path: str) -> None:
        self.files.pop(path, None)

    def generate_upload_url(self, path: str, content_type: str) -> str:
        return f"/media/{path}"

    def generate_download_url(self, path: str, *args: object, **kwargs: object) -> str:
        return f"/media/{path}"

    def read_bytes(self, path: str, max_bytes: int) -> bytes:
        if self.read_error is not None:
            raise self.read_error
        if path in self.missing:
            raise ObjectNotFoundError(path)
        data = self.files.get(path, self.default)
        if len(data) > max_bytes:
            raise ObjectTooLargeError(path, max_bytes, len(data))
        return data

    def write_bytes(self, path: str, data: bytes, content_type: str) -> None:
        self.files[path] = data
        self.writes.append(path)

    def purge_old_versions(self, path: str) -> None:
        if self.purge_error is not None:
            raise self.purge_error
        self.purges.append(path)


def use_photo_storage(
    monkeypatch: pytest.MonkeyPatch, storage: PhotoStorage | None = None
) -> PhotoStorage:
    """Serve confirm and the job from one in-memory storage."""
    store = storage or PhotoStorage()
    monkeypatch.setattr(media_service, "get_storage_adapter", lambda: store)
    monkeypatch.setattr(details_job, "get_storage_adapter", lambda: store)
    return store


def job_sessions(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=engine, class_=AsyncSession, autoflush=False, expire_on_commit=False
    )


async def run_photo_details(
    engine: AsyncEngine, *, refresh: AsyncSession | None = None
) -> list[UUID]:
    """Claim and run every due job (only ``photo.details`` is expected).

    Returns the ids of the jobs that ran. A retried job is not due again until
    its backoff passes, so the loop ends. The job writes through its own
    sessions; pass the test's session as ``refresh`` to reload the media rows
    it holds, as a new request's session would.
    """
    sessions = job_sessions(engine)
    worker = JobWorker(
        session_factory=sessions,
        idle_sleep_seconds=0.01,
        heartbeat_seconds=60,
        grace_seconds=0.05,
        concurrency=1,
        worker_id=WORKER,
    )
    ran: list[UUID] = []
    while (job := await claim_next(WORKER, session_factory=sessions)) is not None:
        assert job.kind == details_job.PHOTO_DETAILS_KIND, job.kind
        await worker.run_job(job)
        ran.append(job.id)
    if refresh is not None:
        held = [
            row.id
            for row in list(refresh.sync_session.identity_map.values())
            if isinstance(row, Media)
        ]
        if held:
            await refresh.execute(
                select(Media)
                .where(Media.id.in_(held))
                .execution_options(populate_existing=True)
            )
    return ran
