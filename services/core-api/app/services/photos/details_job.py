"""The ``photo.details`` job: read a new image, remove its location, release it.

See the ``photo-intake`` OpenSpec change (design D2, D3, D4, D5, Observability).

- **Reading.** The stored file is read with the upload size cap. Its date and
  GPS position are read in memory, and the position becomes a town-level place
  (``places.nearest_place``). Suggestions are written only when the file had
  not been read before (``details_read_at`` null), so a re-run never refills a
  suggestion the uploader dismissed, and never for a captured page
  (``from_capture``).
- **Cleaning.** ``strip.strip_location`` removes GPS, camera owner and serial
  fields and location XMP without re-encoding. When anything changed, the
  cleaned file replaces the stored one (``StorageAdapter.write_bytes``, which
  on a versioned bucket deletes the replaced version) and ``size_bytes``
  follows it.
- **Releasing.** The job sets ``details_read_at`` and ``prepared_at``. Setting
  ``prepared_at`` is what makes the image readable by others
  (``media_access``), so ``media.created`` is noted here, in each legacy whose
  view carries the item, rather than at confirmation.
- **Failing.** A file that cannot be read or cleaned safely
  (``PhotoFileError``) fails the job at once: the same bytes fail the same way
  every time. Storage errors are retried with the worker's backoff, up to the
  kind's ``max_attempts``. Either way a failed photo keeps ``prepared_at``
  null, so it stays with its uploader and is never released with its
  location. The job makes no model call, writes no usage row and never waits.

Pillow work runs in a thread. Coordinates, place names and dates are never
logged, stored on the span or kept beyond the suggestion columns.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from uuid import UUID

from botocore.exceptions import (  # type: ignore[import-untyped]
    BotoCoreError,
    ClientError,
)
from opentelemetry import trace
from prometheus_client import Counter, Histogram
from sqlalchemy.ext.asyncio import AsyncSession

from ...adapters.storage import (
    ObjectNotFoundError,
    ObjectTooLargeError,
    get_storage_adapter,
)
from ...config.settings import get_settings
from ...jobs import JobContext, PermanentJobError, RetryableJobError, job_kind
from ...models.job import Job
from ...models.media import Media
from ..capture.page_read import _assert_lease
from ..media import _load_world_legacies, _note_media
from .errors import PhotoFileError, UnhandledLayoutError
from .metadata import read_details
from .places import nearest_place
from .queue import PHOTO_DETAILS_KIND, PhotoDetailsPayload
from .strip import strip_location

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.photos")

# Pillow logs each Exif tag it parses, values included (dates, GPS), at DEBUG.
# Keep that out of the logs even when the service runs at LOG_LEVEL=debug.
_pil_logger = logging.getLogger("PIL")
if _pil_logger.level < logging.INFO:  # NOTSET (0) follows the root's level
    _pil_logger.setLevel(logging.INFO)

OUTCOME_PREPARED = "prepared"
OUTCOME_NOTHING_TO_STRIP = "nothing_to_strip"
OUTCOME_FAILED = "failed"

PHOTO_DETAILS_TOTAL = Counter(
    "core_api_photo_details_total",
    "photo.details results: prepared (location removed), nothing_to_strip, "
    "or failed (the job gave up; the photo stays with its uploader)",
    ["outcome"],
)
PHOTO_DETAILS_DURATION = Histogram(
    "core_api_photo_details_duration_seconds",
    "Seconds one photo.details run spends reading, cleaning and writing a photo",
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0),
)


@dataclass(frozen=True)
class _Target:
    """What the job needs from the media row, read before the file."""

    media_id: UUID
    storage_path: str
    content_type: str
    # The latest plausible date for the file's own date: the upload day.
    uploaded_on: date
    from_capture: bool
    wants_suggestions: bool


@dataclass(frozen=True)
class _Examined:
    """What the file said, and the cleaned bytes.

    The date and place are suggestion values only; they stay out of ``repr``
    so they cannot reach a log line by accident.
    """

    format: str
    had_date: bool
    had_gps: bool
    stripped: bool
    data: bytes = field(repr=False)
    taken_on: date | None = field(default=None, repr=False)
    place: str | None = field(default=None, repr=False)


def _examine(data: bytes, *, latest: date, wants_suggestions: bool) -> _Examined:
    """Read the file's details and clean it. CPU work: run it in a thread.

    The coordinates exist only inside this function, long enough to name a
    town. Raises ``PhotoFileError`` for a file that cannot be read or cleaned.
    """
    details = read_details(data, latest=latest)
    place: str | None = None
    if (
        wants_suggestions
        and details.latitude is not None
        and details.longitude is not None
    ):
        place = nearest_place(details.latitude, details.longitude)
    cleaned = strip_location(data)
    return _Examined(
        format=details.format,
        had_date=details.taken_on is not None,
        had_gps=details.had_gps,
        stripped=cleaned.changed,
        data=cleaned.data,
        taken_on=details.taken_on if wants_suggestions else None,
        place=place,
    )


async def _load(ctx: JobContext, media_id: UUID) -> _Target | None:
    """The media row's path and flags, or None when it is gone."""
    async with ctx.session_factory() as db:
        media = await db.get(Media, media_id)
        if media is None:
            await db.rollback()
            return None
        created = media.created_at or datetime.now(UTC)
        target = _Target(
            media_id=media.id,
            storage_path=media.storage_path,
            content_type=media.content_type,
            uploaded_on=created.date(),
            from_capture=media.from_capture,
            wants_suggestions=media.details_read_at is None and not media.from_capture,
        )
        await db.rollback()
    return target


async def _read(path: str) -> bytes:
    """The stored file; a missing or oversized file fails for good."""
    storage = get_storage_adapter()
    try:
        return await asyncio.to_thread(
            storage.read_bytes, path, get_settings().max_upload_size_bytes
        )
    except ObjectNotFoundError as exc:
        raise PermanentJobError("photo_missing") from exc
    except ObjectTooLargeError as exc:
        raise PermanentJobError("photo_too_large") from exc
    except (ClientError, BotoCoreError, OSError) as exc:
        raise RetryableJobError("storage_unavailable") from exc


async def _write(target: _Target, data: bytes) -> None:
    """Replace the stored file with the cleaned one."""
    storage = get_storage_adapter()
    try:
        await asyncio.to_thread(
            storage.write_bytes, target.storage_path, data, target.content_type
        )
    except (ClientError, BotoCoreError, OSError) as exc:
        raise RetryableJobError("storage_unavailable") from exc


async def _purge_old_versions(target: _Target) -> None:
    """Make sure no earlier copy of the file lives on before the photo is released.

    A run that wrote the cleaned file but failed to delete the replaced version
    is retried against a file with nothing left to strip, so the retry must
    sweep the old version itself rather than release with it still stored.
    """
    storage = get_storage_adapter()
    try:
        await asyncio.to_thread(storage.purge_old_versions, target.storage_path)
    except (ClientError, BotoCoreError, OSError) as exc:
        raise RetryableJobError("storage_unavailable") from exc


async def _record(ctx: JobContext, target: _Target, examined: _Examined) -> bool | None:
    """Write the columns and, on release, note ``media.created``.

    Returns whether this run released the photo, or None when the row is gone.
    """
    async with ctx.session_factory() as db:
        try:
            await _assert_lease(db, ctx)
            media = await db.get(
                Media, target.media_id, with_for_update=True, populate_existing=True
            )
            if media is None:
                await db.rollback()
                return None
            now = datetime.now(UTC)
            if media.from_capture:
                # A captured page never carries suggestions, even when it was
                # marked a page after an earlier run read it.
                media.suggested_taken_on = None
                media.suggested_place = None
            elif media.details_read_at is None:
                media.suggested_taken_on = examined.taken_on
                media.suggested_place = examined.place
            if media.details_read_at is None:
                media.details_read_at = now
            resized = media.size_bytes != len(examined.data)
            if resized:
                media.size_bytes = len(examined.data)
            released = media.prepared_at is None and media.confirmed_at is not None
            if released:
                legacy_ids = await _load_world_legacies(db, media.id)
                media.prepared_at = now
                _note_media(db, "media.created", media.id, legacy_ids)
            elif resized and media.confirmed_at is not None:
                # Already visible (an image from before this change): its size
                # is part of what readers see.
                legacy_ids = await _load_world_legacies(db, media.id)
                _note_media(db, "media.updated", media.id, legacy_ids)
            await db.commit()
        except BaseException:
            await db.rollback()
            raise
    return released


async def photo_details_on_failed(db: AsyncSession, job: Job) -> None:
    """The job gave up: count it. The photo stays held back for its uploader."""
    PHOTO_DETAILS_TOTAL.labels(outcome=OUTCOME_FAILED).inc()
    logger.warning(
        "photo.details.failed",
        extra={
            "media_id": str((job.payload or {}).get("media_id")),
            "job_id": str(job.id),
            "attempt": job.attempts,
        },
    )


@job_kind(
    PHOTO_DETAILS_KIND,
    payload_model=PhotoDetailsPayload,
    priority=50,
    max_concurrent=1,
    on_failed=photo_details_on_failed,
)
async def prepare_photo(ctx: JobContext, payload: PhotoDetailsPayload) -> None:
    """Read, clean and release one image."""
    started = time.monotonic()
    with tracer.start_as_current_span("photo.details") as span:
        span.set_attribute("media_id", str(payload.media_id))
        try:
            target = await _load(ctx, payload.media_id)
            if target is None:
                span.set_attribute("photo.gone", True)
                return
            span.set_attribute("from_capture", target.from_capture)
            data = await _read(target.storage_path)
            try:
                examined = await asyncio.to_thread(
                    _examine,
                    data,
                    latest=target.uploaded_on,
                    wants_suggestions=target.wants_suggestions,
                )
            except UnhandledLayoutError as exc:
                raise PermanentJobError("photo_layout_unhandled") from exc
            except PhotoFileError as exc:
                raise PermanentJobError("photo_malformed") from exc
            del data
            span.set_attribute("format", examined.format)
            span.set_attribute("had_date", examined.had_date)
            span.set_attribute("had_gps", examined.had_gps)
            span.set_attribute("stripped", examined.stripped)
            if examined.stripped:
                await _write(target, examined.data)
                await ctx.heartbeat()
            await _purge_old_versions(target)
            released = await _record(ctx, target, examined)
            if released is None:
                span.set_attribute("photo.gone", True)
                return
            span.set_attribute("released", released)
        finally:
            PHOTO_DETAILS_DURATION.observe(time.monotonic() - started)

    PHOTO_DETAILS_TOTAL.labels(
        outcome=OUTCOME_PREPARED if examined.stripped else OUTCOME_NOTHING_TO_STRIP
    ).inc()
    logger.info(
        "photo.details.read",
        extra={
            "media_id": str(target.media_id),
            "had_date": examined.had_date,
            "had_gps": examined.had_gps,
            "stripped": examined.stripped,
        },
    )
