"""Durable storage cleanup for media files (``story-attachments`` D8).

Call ``enqueue_storage_cleanup`` inside the transaction that deletes the media
records, before commit, so the work survives a crash between the commit and the
storage call. Enqueueing a key that is already pending is a no-op.

After the commit, ``attempt_storage_cleanup`` (request paths) or
``drain_storage_cleanup`` (the jobs worker) deletes each object and removes its
row. A failed delete keeps the row, bumps ``attempts`` and is counted, so the
work can be retried; it never undoes the deletion that enqueued it. Draining is
idempotent: deleting an absent object succeeds in both storage adapters, which
counts as confirmed absence, so a repeated or concurrent attempt is harmless.

Storage keys and file names are never logged here.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.storage import StorageAdapter, get_storage_adapter
from ..database import get_async_session_factory
from ..models.media_storage_cleanup import MediaStorageCleanup
from ..observability.metrics import MEDIA_FILE_DELETE_FAILURES

logger = logging.getLogger(__name__)

# Keeps each IN (...) list well below driver parameter limits.
_CHUNK = 500
CLEANUP_BATCH_LIMIT = 500
CLEANUP_INTERVAL_SECONDS = 300
CLEANUP_RETRY_INTERVAL_SECONDS = 60


@dataclass(frozen=True)
class CleanupResult:
    """What one cleanup attempt did: objects removed and deletes that failed."""

    deleted: int = 0
    failed: int = 0


def _chunks(items: Sequence[str]) -> Iterable[Sequence[str]]:
    for start in range(0, len(items), _CHUNK):
        yield items[start : start + _CHUNK]


async def enqueue_storage_cleanup(
    db: AsyncSession, storage_paths: Iterable[str]
) -> None:
    """Add a pending cleanup row per storage key, skipping keys already pending.

    Does not commit: the caller's transaction owns the write.
    """
    paths = sorted({p for p in storage_paths if p})
    if not paths:
        return
    insert_fn = (
        pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    )
    for chunk in _chunks(paths):
        stmt = insert_fn(MediaStorageCleanup).values(
            [{"id": uuid4(), "storage_path": p} for p in chunk]
        )
        await db.execute(stmt.on_conflict_do_nothing(index_elements=["storage_path"]))


async def _pending(
    db: AsyncSession, paths: Sequence[str] | None, limit: int | None
) -> list[tuple[UUID, str]]:
    base = select(MediaStorageCleanup.id, MediaStorageCleanup.storage_path).order_by(
        MediaStorageCleanup.created_at, MediaStorageCleanup.id
    )
    if paths is None:
        query = base.limit(limit) if limit is not None else base
        return [(row_id, path) for row_id, path in (await db.execute(query)).all()]
    rows: list[tuple[UUID, str]] = []
    for chunk in _chunks(paths):
        result = await db.execute(
            base.where(MediaStorageCleanup.storage_path.in_(list(chunk)))
        )
        rows.extend((row_id, path) for row_id, path in result.all())
    return rows[:limit] if limit is not None else rows


async def drain_storage_cleanup(
    db: AsyncSession,
    storage: StorageAdapter,
    paths: Iterable[str] | None = None,
    *,
    limit: int | None = None,
) -> CleanupResult:
    """Delete pending objects from storage and acknowledge them.

    ``paths`` limits the attempt to those keys (the request that enqueued
    them); ``None`` takes every pending row, oldest first, up to ``limit``.
    Each object is deleted in its own call. Success, including an object that
    is already gone, removes the row. A failure keeps it, increments
    ``attempts`` and ``core_api_media_file_delete_failures_total``, and is
    logged. Commits its own bookkeeping. Safe to call twice or concurrently.
    """
    wanted = sorted({p for p in paths if p}) if paths is not None else None
    if wanted is not None and not wanted:
        return CleanupResult()
    rows = await _pending(db, wanted, limit)
    if not rows:
        return CleanupResult()

    done: list[UUID] = []
    failed: list[UUID] = []
    for row_id, path in rows:
        try:
            # Storage clients block; keep the event loop free.
            await asyncio.to_thread(storage.delete_file, path)
        except Exception as exc:  # any storage error leaves the row for retry
            failed.append(row_id)
            MEDIA_FILE_DELETE_FAILURES.inc()
            logger.warning(
                "media.file_delete_failed",
                extra={"cleanup_id": str(row_id), "error": type(exc).__name__},
            )
        else:
            done.append(row_id)

    for start in range(0, len(done), _CHUNK):
        await db.execute(
            delete(MediaStorageCleanup).where(
                MediaStorageCleanup.id.in_(done[start : start + _CHUNK])
            )
        )
    for start in range(0, len(failed), _CHUNK):
        await db.execute(
            update(MediaStorageCleanup)
            .where(MediaStorageCleanup.id.in_(failed[start : start + _CHUNK]))
            .values(
                attempts=MediaStorageCleanup.attempts + 1,
                last_attempt_at=func.now(),
            )
        )
    await db.commit()
    return CleanupResult(deleted=len(done), failed=len(failed))


async def attempt_storage_cleanup(
    db: AsyncSession,
    storage_factory: Callable[[], StorageAdapter],
    paths: Iterable[str],
) -> CleanupResult:
    """Drain ``paths`` right after the deleting transaction commits. Never raises.

    The deletion is already committed, so nothing here may fail it: an adapter
    that cannot be built, or bookkeeping that cannot be written, is logged and
    reported as failed, and the cleanup rows stay pending for the worker.
    """
    wanted = sorted({p for p in paths if p})
    if not wanted:
        return CleanupResult()
    try:
        storage = storage_factory()
    except Exception as exc:
        MEDIA_FILE_DELETE_FAILURES.inc(len(wanted))
        logger.error(
            "media.storage_cleanup_unavailable",
            extra={"pending": len(wanted), "error": type(exc).__name__},
        )
        return CleanupResult(failed=len(wanted))
    try:
        return await drain_storage_cleanup(db, storage, wanted)
    except Exception as exc:
        # Storage failures are counted inside the drain; this is the database.
        # Only the type is logged: a database error can quote storage keys.
        logger.error(
            "media.storage_cleanup_error",
            extra={"pending": len(wanted), "error": type(exc).__name__},
        )
        with contextlib.suppress(Exception):
            await db.rollback()
        return CleanupResult(failed=len(wanted))


async def run_storage_cleanup_worker(stop_event: asyncio.Event) -> None:
    """Periodically drain durable storage cleanup work until shutdown.

    Failed deletes use a shorter retry interval. All rows remain pending and
    are retried independently of request-time cleanup attempts.
    """
    while not stop_event.is_set():
        delay = CLEANUP_INTERVAL_SECONDS
        try:
            storage = get_storage_adapter()
            session_factory = get_async_session_factory()
            async with session_factory() as db:
                result = await drain_storage_cleanup(
                    db,
                    storage,
                    limit=CLEANUP_BATCH_LIMIT,
                )
            if result.failed:
                delay = CLEANUP_RETRY_INTERVAL_SECONDS
        except (Exception, asyncio.CancelledError) as exc:
            if isinstance(exc, asyncio.CancelledError):
                raise
            logger.error(
                "media.storage_cleanup_worker_error",
                extra={"error": type(exc).__name__},
            )
            delay = CLEANUP_RETRY_INTERVAL_SECONDS

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=delay)
        except TimeoutError:
            continue
